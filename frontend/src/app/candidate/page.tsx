"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";

import {
  AgentSource,
  ApiError,
  agentChatInVisitorSession,
  createVisitorSession,
  deleteVisitorSession,
  getVisitorMessages,
  isSessionGone,
  VisitorMessage,
  VisitorSession,
} from "@/lib/api";
import {
  apiCandidateAgentChat,
  apiClaimVisitorSession,
  apiCreateConversation,
  apiDeleteConversation,
  apiGetConversation,
  apiGetMyProfile,
  apiGetMyRecommendations,
  apiListConversations,
  apiListPendingConfirmations,
  apiResolvePendingConfirmation,
  apiUpdateMyProfile,
  AuthApiError,
  CandidateProfileOut,
  ConversationDetailOut,
  ConversationSummaryOut,
  FormationRecommendationOut,
  PendingConfirmationOut,
} from "@/lib/authApi";
import { useAuth } from "@/lib/authContext";

const VISITOR_STORAGE_KEY = "smartcampus.visitor-session";

function readPendingVisitorSession(): VisitorSession | null {
  if (typeof window === "undefined") return null;
  const raw = sessionStorage.getItem(VISITOR_STORAGE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as VisitorSession;
  } catch {
    return null;
  }
}

function AssistantSources({ sources }: { sources: AgentSource[] | null | undefined }) {
  const safeSources = sources ?? [];
  return (
    <details className="assistant-sources">
      <summary>Sources ({safeSources.length})</summary>
      {safeSources.length === 0 ? (
        <p>Aucune source officielle citée.</p>
      ) : (
        <ul>
          {safeSources.map((source, index) => (
            <li key={`${source.type ?? "source"}-${source.id ?? index}-${index}`}>
              <strong>
                {source.citation ? `[${source.citation}] ` : ""}
                {source.title ?? source.name ?? "Source officielle"}
              </strong>
              {(source.page !== undefined && source.page !== null) || source.section ? (
                <span>
                  {source.page != null ? ` · p. ${source.page}` : ""}
                  {source.section ? ` · ${source.section}` : ""}
                </span>
              ) : null}
              {source.institution && <span> · {source.institution}</span>}
              {source.excerpt && <p>{source.excerpt}</p>}
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}

function isRetryableServiceError(cause: unknown): boolean {
  return (
    (cause instanceof ApiError || cause instanceof AuthApiError) &&
    [503, 504].includes(cause.status)
  );
}

// ---------------------------------------------------------------------------
// Guest Visitor Chat (Free access without account)
// ---------------------------------------------------------------------------

function VisitorChatPanel({
  onRequestAuth,
}: {
  onRequestAuth: (mode: "login" | "register") => void;
}) {
  const [session, setSession] = useState<VisitorSession | null>(null);
  const [messages, setMessages] = useState<VisitorMessage[]>([]);
  const [content, setContent] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [retryAvailable, setRetryAvailable] = useState(false);
  const [remaining, setRemaining] = useState<number | null>(null);

  function resetSession(message: string) {
    sessionStorage.removeItem(VISITOR_STORAGE_KEY);
    setSession(null);
    setMessages([]);
    setRemaining(null);
    setError(message);
    setRetryAvailable(false);
  }

  function handleError(cause: unknown, fallback: string) {
    if (isSessionGone(cause)) {
      resetSession("Votre session a expiré ou n’existe plus. Commencez-en une nouvelle.");
      return;
    }
    setError(cause instanceof Error ? cause.message : fallback);
  }

  useEffect(() => {
    const restored = readPendingVisitorSession();
    if (!restored) return;
    setSession(restored);
    setRemaining(restored.messages_remaining);
    getVisitorMessages(restored.session_id, restored.access_token)
      .then(setMessages)
      .catch((cause: unknown) => handleError(cause, "Échec de chargement."));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function startSession() {
    setBusy(true);
    setError("");
    try {
      const created = await createVisitorSession();
      sessionStorage.setItem(VISITOR_STORAGE_KEY, JSON.stringify(created));
      setSession(created);
      setRemaining(created.message_limit);
      setMessages([]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Échec de création.");
    } finally {
      setBusy(false);
    }
  }

  async function sendVisitorText(text: string) {
    if (!session || !text.trim()) return;
    setBusy(true);
    setError("");
    setRetryAvailable(false);
    try {
      const reply = await agentChatInVisitorSession(
        session.session_id,
        session.access_token,
        text,
      );
      const refreshedMessages = await getVisitorMessages(
        session.session_id,
        session.access_token,
      );
      setMessages(refreshedMessages);
      if (reply.messages_remaining !== null) {
        setRemaining(reply.messages_remaining);
        const updated = { ...session, messages_remaining: reply.messages_remaining };
        sessionStorage.setItem(VISITOR_STORAGE_KEY, JSON.stringify(updated));
        setSession(updated);
      }
      setContent("");
    } catch (cause) {
      if (isRetryableServiceError(cause)) {
        setError("Le service est temporairement indisponible. Réessayez dans un instant.");
        setRetryAvailable(true);
      } else {
        handleError(cause, "Échec d’envoi.");
      }
      if (!isSessionGone(cause)) {
        getVisitorMessages(session.session_id, session.access_token)
          .then(setMessages)
          .catch(() => undefined);
      }
    } finally {
      setBusy(false);
    }
  }

  async function sendMessage(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await sendVisitorText(content.trim());
  }

  async function endSession() {
    if (!session) return;
    setBusy(true);
    setError("");
    try {
      await deleteVisitorSession(session.session_id, session.access_token);
      sessionStorage.removeItem(VISITOR_STORAGE_KEY);
      setSession(null);
      setMessages([]);
      setRemaining(null);
    } catch (cause) {
      if (isSessionGone(cause)) {
        resetSession("");
        return;
      }
      setError(cause instanceof Error ? cause.message : "Échec de suppression.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel">
      <p className="eyebrow">Espace visiteur (sans compte)</p>
      <h1>Conversation invitée</h1>
      <p>
        Accès libre sans inscription. Votre session est temporaire (liée à cet
        onglet) et vous pourrez l’associer à votre compte candidat à tout moment.
      </p>

      {!session ? (
        <div className="button-row">
          <button className="primary-button" onClick={startSession} disabled={busy}>
            {busy ? "Création…" : "Commencer sans compte"}
          </button>
          <button
            className="secondary-button"
            type="button"
            onClick={() => onRequestAuth("login")}
          >
            Se connecter
          </button>
          <button
            className="secondary-button"
            type="button"
            onClick={() => onRequestAuth("register")}
          >
            Créer un compte candidat
          </button>
        </div>
      ) : (
        <>
          <p className="session-meta">
            Session temporaire valable jusqu’au{" "}
            {new Date(session.expires_at).toLocaleString("fr-FR")} ·{" "}
            {remaining ?? session.message_limit} messages restants
          </p>

          <div className="claim-banner">
            <p>
              Vous souhaitez sauvegarder cette conversation dans votre dossier ?
              Connectez-vous ou créez un compte candidat.
            </p>
            <div className="button-row">
              <button
                className="primary-button"
                type="button"
                onClick={() => onRequestAuth("register")}
              >
                Créer un compte
              </button>
              <button
                className="secondary-button"
                type="button"
                onClick={() => onRequestAuth("login")}
              >
                Se connecter
              </button>
            </div>
          </div>

          <div className="message-list" aria-live="polite" aria-busy={busy}>
            {messages.length === 0 ? (
              <p>Aucun message enregistré.</p>
            ) : (
              messages.map((message) => (
                <article className="message" key={message.id}>
                  <strong>{message.role === "user" ? "Vous" : "Assistant"}</strong>
                  <p>{message.content}</p>
                  {message.role === "assistant" && (
                    <AssistantSources sources={message.sources} />
                  )}
                </article>
              ))
            )}
          </div>

          <form className="message-form" onSubmit={sendMessage}>
            <label htmlFor="visitor-message">Votre message</label>
            <textarea
              id="visitor-message"
              maxLength={2000}
              value={content}
              onChange={(event) => setContent(event.target.value)}
              required
            />
            <div className="button-row">
              <button className="primary-button" disabled={busy || !content.trim()}>
                {busy ? "Envoi…" : "Envoyer"}
              </button>
              <button
                className="secondary-button"
                type="button"
                disabled={busy}
                onClick={endSession}
              >
                Terminer et supprimer la session
              </button>
            </div>
          </form>
        </>
      )}
      {error && (
        <div className="error-message" role="alert">
          <p>{error}</p>
          {retryAvailable && (
            <button
              className="secondary-button"
              type="button"
              disabled={busy || !content.trim()}
              onClick={() => void sendVisitorText(content.trim())}
            >
              Réessayer
            </button>
          )}
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Candidate Login / Registration Panel
// ---------------------------------------------------------------------------

function CandidateAuthPanel({
  initialMode,
  onCancel,
  onSuccess,
}: {
  initialMode: "login" | "register";
  onCancel: () => void;
  onSuccess: () => void;
}) {
  const { login, register } = useAuth();
  const [mode, setMode] = useState<"login" | "register">(initialMode);
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const hasGuestSession = Boolean(readPendingVisitorSession());

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (mode === "login") {
        await login(email, password);
      } else {
        await register(email, fullName, password);
      }
      onSuccess();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Erreur d’authentification.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel">
      <p className="eyebrow">Espace candidat</p>
      <h1>{mode === "login" ? "Connexion candidat" : "Créer un compte candidat"}</h1>
      {hasGuestSession && (
        <p className="session-meta">
          Votre session invitée en cours est conservée. Après identification,
          nous vous proposerons de l’associer à votre compte.
        </p>
      )}

      <form className="auth-form" onSubmit={handleSubmit}>
        {mode === "register" && (
          <div className="form-field">
            <label htmlFor="full-name">Nom complet</label>
            <input
              id="full-name"
              type="text"
              minLength={2}
              required
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
            />
          </div>
        )}
        <div className="form-field">
          <label htmlFor="candidate-email">Email</label>
          <input
            id="candidate-email"
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </div>
        <div className="form-field">
          <label htmlFor="candidate-password">
            Mot de passe{mode === "register" ? " (8 caractères min.)" : ""}
          </label>
          <input
            id="candidate-password"
            type="password"
            required
            minLength={mode === "register" ? 8 : 1}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </div>
        {error && (
          <p className="error-message" role="alert">
            {error}
          </p>
        )}
        <div className="button-row">
          <button className="primary-button" disabled={busy}>
            {busy
              ? "Validation…"
              : mode === "login"
                ? "Se connecter"
                : "Créer mon compte"}
          </button>
          <button className="secondary-button" type="button" onClick={onCancel}>
            Retour à la conversation
          </button>
        </div>
      </form>

      <p style={{ marginTop: "1rem", fontSize: "0.9rem" }}>
        {mode === "login" ? (
          <>
            Pas encore de compte ?{" "}
            <button className="link-button" onClick={() => setMode("register")}>
              Créer un compte candidat
            </button>
          </>
        ) : (
          <>
            Déjà un compte ?{" "}
            <button className="link-button" onClick={() => setMode("login")}>
              Se connecter
            </button>
          </>
        )}
      </p>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Authenticated Candidate Workspace (Explicit Consent Claim + Permanent Chats)
// ---------------------------------------------------------------------------

function AuthenticatedCandidateWorkspace() {
  const { user, withFreshToken } = useAuth();
  const [pendingGuest, setPendingGuest] = useState<VisitorSession | null>(null);
  const [guestMessages, setGuestMessages] = useState<VisitorMessage[]>([]);
  const [explicitConsent, setExplicitConsent] = useState(false);
  const [claimBannerDismissed, setClaimBannerDismissed] = useState(false);

  const [conversations, setConversations] = useState<ConversationSummaryOut[]>([]);
  const [activeConv, setActiveConv] = useState<ConversationDetailOut | null>(null);
  const [profile, setProfile] = useState<CandidateProfileOut | null>(null);
  const [academicLevel, setAcademicLevel] = useState("");
  const [careerGoal, setCareerGoal] = useState("");
  const [diplomeInput, setDiplomeInput] = useState("");
  const [domaineInput, setDomaineInput] = useState("");
  const [recommendations, setRecommendations] = useState<FormationRecommendationOut[]>([]);
  const [orientationPrompt, setOrientationPrompt] = useState("");
  const [messageText, setMessageText] = useState("");
  const [pendingConfirmations, setPendingConfirmations] = useState<PendingConfirmationOut[]>([]);
  const [busy, setBusy] = useState(false);
  const [statusMessage, setStatusMessage] = useState("");
  const [error, setError] = useState("");
  const [retryAvailable, setRetryAvailable] = useState(false);

  const loadWorkspace = useCallback(async () => {
    try {
      const [convList, prof, pendingList] = await Promise.all([
        withFreshToken((t) => apiListConversations(t)),
        withFreshToken((t) => apiGetMyProfile(t)),
        withFreshToken((t) => apiListPendingConfirmations(t)),
      ]);
      setConversations(convList);
      setProfile(prof);
      setPendingConfirmations(pendingList);
      setAcademicLevel(prof.academic_level ?? "");
      setCareerGoal(prof.career_goal ?? "");
      setDomaineInput((prof.interests ?? []).join(", "));
      if (convList.length > 0 && !activeConv) {
        const detail = await withFreshToken((t) =>
          apiGetConversation(t, convList[0].id),
        );
        setActiveConv(detail);
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Erreur de chargement.");
    }
  }, [activeConv, withFreshToken]);

  useEffect(() => {
    loadWorkspace();
  }, [loadWorkspace]);

  // Check if there is a pending anonymous visitor session to propose associating
  useEffect(() => {
    const guest = readPendingVisitorSession();
    if (!guest) return;
    getVisitorMessages(guest.session_id, guest.access_token)
      .then((msgs) => {
        setPendingGuest(guest);
        setGuestMessages(msgs);
      })
      .catch(() => {
        // Expired or invalid guest session -> clean up silently
        sessionStorage.removeItem(VISITOR_STORAGE_KEY);
      });
  }, []);

  async function handleClaimGuestSession() {
    if (!pendingGuest || !explicitConsent) return;
    setBusy(true);
    setError("");
    setStatusMessage("");
    try {
      const result = await withFreshToken((t) =>
        apiClaimVisitorSession(
          t,
          pendingGuest.session_id,
          pendingGuest.access_token,
          true,
        ),
      );
      sessionStorage.removeItem(VISITOR_STORAGE_KEY);
      setPendingGuest(null);
      setGuestMessages([]);
      setExplicitConsent(false);
      setActiveConv(result.conversation);
      setStatusMessage(
        result.already_claimed
          ? "Cette conversation était déjà associée à votre compte."
          : `Conversation associée avec succès (${result.messages_imported} message(s) conservé(s)).`,
      );
      const updatedList = await withFreshToken((t) => apiListConversations(t));
      setConversations(updatedList);
    } catch (cause) {
      setError(
        cause instanceof AuthApiError
          ? cause.message
          : "Impossible d’associer la session invitée.",
      );
    } finally {
      setBusy(false);
    }
  }

  function handleDismissGuestSession() {
    sessionStorage.removeItem(VISITOR_STORAGE_KEY);
    setPendingGuest(null);
    setGuestMessages([]);
    setExplicitConsent(false);
    setClaimBannerDismissed(true);
  }

  async function openConversation(id: number) {
    setBusy(true);
    setError("");
    try {
      const detail = await withFreshToken((t) => apiGetConversation(t, id));
      setActiveConv(detail);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Chargement impossible.");
    } finally {
      setBusy(false);
    }
  }

  async function handleNewConversation() {
    setBusy(true);
    setError("");
    try {
      const created = await withFreshToken((t) => apiCreateConversation(t));
      setActiveConv(created);
      const list = await withFreshToken((t) => apiListConversations(t));
      setConversations(list);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Création impossible.");
    } finally {
      setBusy(false);
    }
  }

  async function sendCandidateText(text: string) {
    if (!activeConv || !text.trim()) return;
    setBusy(true);
    setError("");
    setRetryAvailable(false);
    setStatusMessage("");
    try {
      const reply = await withFreshToken((t) =>
        apiCandidateAgentChat(t, activeConv.id, text),
      );
      if (reply.pending_confirmations.length > 0) {
        setPendingConfirmations((prev) => {
          const existingIds = new Set(prev.map((p) => p.action_id));
          const fresh = reply.pending_confirmations.filter(
            (p) => !existingIds.has(p.action_id),
          );
          return [...fresh, ...prev];
        });
      }
      setMessageText("");
      const [detail, list] = await Promise.all([
        withFreshToken((t) => apiGetConversation(t, activeConv.id)),
        withFreshToken((t) => apiListConversations(t)),
      ]);
      setActiveConv(detail);
      setConversations(list);
    } catch (cause) {
      if (isRetryableServiceError(cause)) {
        setError("Le service est temporairement indisponible. Réessayez dans un instant.");
        setRetryAvailable(true);
      } else {
        setError(cause instanceof Error ? cause.message : "Envoi impossible.");
      }
      withFreshToken((t) => apiGetConversation(t, activeConv.id))
        .then(setActiveConv)
        .catch(() => undefined);
    } finally {
      setBusy(false);
    }
  }

  async function handleSendMessage(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    await sendCandidateText(messageText.trim());
  }

  async function handleResolvePendingAction(actionId: string, approved: boolean) {
    setBusy(true);
    setError("");
    setStatusMessage("");
    try {
      const resolved = await withFreshToken((t) =>
        apiResolvePendingConfirmation(t, actionId, approved),
      );
      setPendingConfirmations((prev) =>
        prev.filter((p) => p.action_id !== actionId),
      );
      if (resolved.status === "confirmed") {
        setStatusMessage(`Action confirmée et exécutée : ${resolved.summary}`);
        const prof = await withFreshToken((t) => apiGetMyProfile(t));
        setProfile(prof);
        setAcademicLevel(prof.academic_level ?? "");
        setCareerGoal(prof.career_goal ?? "");
      } else {
        setStatusMessage("Action annulée — aucune modification enregistrée.");
      }
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Traitement impossible.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteConversation(id: number) {
    setBusy(true);
    setError("");
    try {
      await withFreshToken((t) => apiDeleteConversation(t, id));
      const list = await withFreshToken((t) => apiListConversations(t));
      setConversations(list);
      if (activeConv?.id === id) {
        setActiveConv(
          list.length > 0
            ? await withFreshToken((t) => apiGetConversation(t, list[0].id))
            : null,
        );
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Suppression impossible.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveProfile(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError("");
    setStatusMessage("");
    try {
      const interests = domaineInput
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const updated = await withFreshToken((t) =>
        apiUpdateMyProfile(t, {
          academic_level: academicLevel.trim() || null,
          career_goal: careerGoal.trim() || null,
          interests: interests.length > 0 ? interests : null,
        }),
      );
      setProfile(updated);
      setStatusMessage("Profil candidat mis à jour.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Mise à jour impossible.");
    } finally {
      setBusy(false);
    }
  }

  async function handleComputeRecommendations() {
    setBusy(true);
    setError("");
    setOrientationPrompt("");
    setRecommendations([]);
    try {
      const res = await withFreshToken((t) =>
        apiGetMyRecommendations(t, {
          diplome: diplomeInput.trim() || undefined,
          niveau: academicLevel.trim() || undefined,
          domaine: domaineInput.trim() || undefined,
          objectifs: careerGoal.trim() || undefined,
        }),
      );
      setRecommendations(res.recommendations);
    } catch (cause) {
      if (
        cause instanceof AuthApiError &&
        cause.status === 409 &&
        typeof cause.detail === "object" &&
        cause.detail !== null &&
        "follow_up_question" in cause.detail
      ) {
        setOrientationPrompt(
          String(
            (cause.detail as { follow_up_question?: string }).follow_up_question ??
              cause.message,
          ),
        );
      } else {
        setError(
          cause instanceof Error
            ? cause.message
            : "Impossible de calculer les recommandations.",
        );
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="workspace-grid">
      {/* Explicit Consent Banner for Pending Visitor Session */}
      {pendingGuest && !claimBannerDismissed && (
        <section className="panel claim-banner-card" role="region" aria-label="Association de conversation invitée">
          <p className="eyebrow">Conversation invitée détectée</p>
          <h2>Conserver votre conversation précédente ?</h2>
          <p>
            Vous avez commencé une session temporaire en tant que visiteur (
            <strong>{guestMessages.length} message(s)</strong>). Après
            vérification que cette session vous appartient, vous pouvez
            l’associer définitivement à votre profil candidat ({user?.email}).
          </p>
          <label className="consent-checkbox">
            <input
              type="checkbox"
              checked={explicitConsent}
              onChange={(e) => setExplicitConsent(e.target.checked)}
            />
            <span>
              J’accepte explicitement d’associer cette conversation invitée à mon
              compte candidat.
            </span>
          </label>
          <div className="button-row" style={{ marginTop: "0.75rem" }}>
            <button
              className="primary-button"
              disabled={busy || !explicitConsent}
              onClick={handleClaimGuestSession}
            >
              {busy ? "Association…" : "Associer à mon compte"}
            </button>
            <button
              className="secondary-button"
              type="button"
              disabled={busy}
              onClick={handleDismissGuestSession}
            >
              Ne pas associer
            </button>
          </div>
        </section>
      )}

      {statusMessage && <p className="success-message">{statusMessage}</p>}
      {error && (
        <div className="error-message" role="alert">
          <p>{error}</p>
          {retryAvailable && (
            <button
              className="secondary-button"
              type="button"
              disabled={busy || !messageText.trim()}
              onClick={() => void sendCandidateText(messageText.trim())}
            >
              Réessayer
            </button>
          )}
        </div>
      )}

      {/* Pending HITL Confirmations for Mutating Agent Tools */}
      {pendingConfirmations.map((pc) => (
        <section
          className="panel claim-banner-card"
          key={pc.action_id}
          role="region"
          aria-label="Confirmation d'action requise"
        >
          <p className="eyebrow">Confirmation explicite requise</p>
          <h2>Valider cette opération ?</h2>
          <p>{pc.summary}</p>
          <div className="button-row" style={{ marginTop: "0.75rem" }}>
            <button
              className="primary-button"
              type="button"
              disabled={busy}
              onClick={() => handleResolvePendingAction(pc.action_id, true)}
            >
              Confirmer l’opération
            </button>
            <button
              className="secondary-button"
              type="button"
              disabled={busy}
              onClick={() => handleResolvePendingAction(pc.action_id, false)}
            >
              Annuler
            </button>
          </div>
        </section>
      ))}

      {/* Permanent Conversations Section */}
      <section className="panel">
        <div className="top-bar">
          <div>
            <p className="eyebrow">Mes conversations</p>
            <h1>Espace candidat — {user?.full_name}</h1>
          </div>
          <button
            className="primary-button"
            type="button"
            disabled={busy}
            onClick={handleNewConversation}
          >
            + Nouvelle conversation
          </button>
        </div>

        <div className="conversation-tabs">
          {conversations.length === 0 ? (
            <p>Aucune conversation enregistrée pour le moment.</p>
          ) : (
            conversations.map((c) => (
              <button
                key={c.id}
                type="button"
                className={
                  activeConv?.id === c.id ? "tab-button active" : "tab-button"
                }
                onClick={() => openConversation(c.id)}
              >
                {c.title || `Conversation #${c.id}`} ({c.message_count})
              </button>
            ))
          )}
        </div>

        {activeConv && (
          <div style={{ marginTop: "1rem" }}>
            <div className="top-bar">
              <span className="session-meta">
                {activeConv.title || `Conversation #${activeConv.id}`}
                {activeConv.visitor_session_id ? " · Issue d’une session invitée" : ""}
              </span>
              <button
                type="button"
                className="link-button"
                disabled={busy}
                onClick={() => handleDeleteConversation(activeConv.id)}
              >
                Supprimer
              </button>
            </div>

            <div className="message-list" aria-live="polite" aria-busy={busy}>
              {activeConv.messages.length === 0 ? (
                <p>Aucun message dans cette conversation.</p>
              ) : (
                activeConv.messages.map((m) => (
                  <article className="message" key={m.id}>
                    <strong>{m.role === "user" ? "Vous" : "Assistant"}</strong>
                    <p>{m.content}</p>
                    {m.role === "assistant" && (
                      <AssistantSources sources={m.sources} />
                    )}
                  </article>
                ))
              )}
            </div>

            <form className="message-form" onSubmit={handleSendMessage}>
              <label htmlFor="candidate-message">Nouveau message</label>
              <textarea
                id="candidate-message"
                maxLength={4000}
                value={messageText}
                onChange={(e) => setMessageText(e.target.value)}
                required
              />
              <div className="button-row">
                <button
                  className="primary-button"
                  disabled={busy || !messageText.trim()}
                >
                  {busy ? "Envoi…" : "Envoyer"}
                </button>
              </div>
            </form>
          </div>
        )}
      </section>

      {/* Candidate Profile & Personalized Orientation Section */}
      {profile && (
        <section className="panel">
          <p className="eyebrow">Parcours d’orientation personnalisée</p>
          <h2>Mon profil &amp; recommandations</h2>
          <form className="auth-form" onSubmit={handleSaveProfile}>
            <div className="form-field">
              <label htmlFor="diplome-input">Diplôme actuel ou préparé</label>
              <input
                id="diplome-input"
                type="text"
                placeholder="ex: Baccalauréat Mathématiques, Prépa, Licence..."
                value={diplomeInput}
                onChange={(e) => setDiplomeInput(e.target.value)}
              />
            </div>
            <div className="form-field">
              <label htmlFor="academic-level">Niveau d’études</label>
              <input
                id="academic-level"
                type="text"
                placeholder="ex: Terminale Mathématiques, Bac+2, Licence 3..."
                value={academicLevel}
                onChange={(e) => setAcademicLevel(e.target.value)}
              />
            </div>
            <div className="form-field">
              <label htmlFor="domaine-input">Domaine &amp; intérêts</label>
              <input
                id="domaine-input"
                type="text"
                placeholder="ex: Informatique, IA, Gestion, Finance..."
                value={domaineInput}
                onChange={(e) => setDomaineInput(e.target.value)}
              />
            </div>
            <div className="form-field">
              <label htmlFor="career-goal">Objectifs professionnels</label>
              <input
                id="career-goal"
                type="text"
                placeholder="ex: Devenir ingénieur en IA, Management..."
                value={careerGoal}
                onChange={(e) => setCareerGoal(e.target.value)}
              />
            </div>
            <div className="button-row">
              <button className="secondary-button" disabled={busy}>
                Enregistrer le profil
              </button>
              <button
                className="primary-button"
                type="button"
                disabled={busy}
                onClick={handleComputeRecommendations}
              >
                Obtenir mes recommandations
              </button>
            </div>
          </form>

          {orientationPrompt && (
            <div className="claim-banner" role="status" style={{ marginTop: "1rem" }}>
              <p>
                <strong>Profil incomplet :</strong> {orientationPrompt}
              </p>
            </div>
          )}

          {recommendations.length > 0 && (
            <div className="message-list" style={{ marginTop: "1rem" }}>
              {recommendations.map((rec) => (
                <article className="message" key={rec.formation_id}>
                  <strong>
                    {rec.name} ({rec.institution}) · Score {rec.score}/100 ·{" "}
                    {rec.eligibility_status}
                  </strong>
                  <p>{rec.justification}</p>
                  {rec.tuition_preview && (
                    <p>Tarif indicatif : {rec.tuition_preview}</p>
                  )}
                </article>
              ))}
            </div>
          )}
        </section>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main /candidate Page
// ---------------------------------------------------------------------------

export default function CandidatePage() {
  const { user, logout, isLoading } = useAuth();
  const [authView, setAuthView] = useState<"login" | "register" | null>(null);

  if (isLoading) {
    return (
      <main className="page-shell">
        <p>Chargement…</p>
      </main>
    );
  }

  return (
    <main className="page-shell">
      <div className="top-bar">
        <Link href="/" className="back-link">
          ← Accueil
        </Link>
        {user ? (
          <span className="user-badge">
            {user.full_name} ({user.role}){" "}
            <button className="link-button" onClick={() => logout()}>
              Se déconnecter
            </button>
          </span>
        ) : (
          <div className="button-row">
            <button
              className="link-button"
              onClick={() => setAuthView("login")}
            >
              Se connecter
            </button>
            <button
              className="link-button"
              onClick={() => setAuthView("register")}
            >
              Créer un compte
            </button>
          </div>
        )}
      </div>

      {user ? (
        user.canonical_role === "candidat" ? (
          <AuthenticatedCandidateWorkspace />
        ) : (
          <section className="panel">
            <p className="eyebrow">Rôle responsable</p>
            <h1>Vous êtes connecté en tant que responsable</h1>
            <p>
              L’espace candidat est dédié aux candidats. Accédez à votre portail
              dédié ou déconnectez-vous pour tester un compte candidat.
            </p>
            <div className="button-row">
              <Link href="/responsible" className="primary-button">
                Aller à l’espace responsable
              </Link>
              <button className="secondary-button" onClick={() => logout()}>
                Se déconnecter
              </button>
            </div>
          </section>
        )
      ) : authView ? (
        <CandidateAuthPanel
          initialMode={authView}
          onCancel={() => setAuthView(null)}
          onSuccess={() => setAuthView(null)}
        />
      ) : (
        <VisitorChatPanel onRequestAuth={(mode) => setAuthView(mode)} />
      )}
    </main>
  );
}
