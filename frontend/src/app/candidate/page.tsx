"use client";

import Link from "next/link";
import { FormEvent, type KeyboardEvent, type ReactNode, useCallback, useEffect, useRef, useState } from "react";

import { BrandLink } from "@/components/BrandLink";
import { CampusOrb } from "@/components/CampusOrb";
import { ThinkingIndicator } from "@/components/ThinkingIndicator";
import {
  AgentSource,
  ApiError,
  agentChatInVisitorSession,
  createVisitorSession,
  deleteVisitorSession,
  FIRST_QUESTION_KEY,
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

function renderInlineMarkdown(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const tokenPattern = /\*\*(.+?)\*\*|__(.+?)__|`([^`]+)`|\[(\d+)\]/g;
  let cursor = 0;
  let match: RegExpExecArray | null;
  let key = 0;

  while ((match = tokenPattern.exec(text)) !== null) {
    if (match.index > cursor) {
      nodes.push(text.slice(cursor, match.index));
    }
    if (match[1] || match[2]) {
      nodes.push(<strong key={`strong-${key}`}>{match[1] ?? match[2]}</strong>);
    } else if (match[3]) {
      nodes.push(<code key={`code-${key}`}>{match[3]}</code>);
    } else if (match[4]) {
      nodes.push(
        <sup className="citation-chip" key={`citation-${key}`}>
          {match[4]}
        </sup>,
      );
    }
    cursor = tokenPattern.lastIndex;
    key += 1;
  }
  if (cursor < text.length) nodes.push(text.slice(cursor));
  return nodes;
}

function MessageContent({ content }: { content: string }) {
  type ListItem = { text: string; number: number };
  type Block =
    | { type: "paragraph"; lines: string[] }
    | { type: "heading"; level: number; text: string }
    | { type: "list"; ordered: boolean; items: ListItem[] }
    | { type: "code"; text: string };

  const blocks: Block[] = [];
  let paragraph: string[] = [];
  let list: { ordered: boolean; items: ListItem[] } | null = null;
  let codeLines: string[] | null = null;

  const flushParagraph = () => {
    if (paragraph.length) blocks.push({ type: "paragraph", lines: paragraph });
    paragraph = [];
  };
  const flushList = () => {
    if (list) blocks.push({ type: "list", ...list });
    list = null;
  };

  const sourceLines = content.replace(/\r\n?/g, "\n").split("\n");
  const lines = sourceLines.flatMap((line) => {
    const markers = Array.from(line.matchAll(/(?:^|\s)(\d{1,2})[.)]\s+/g));
    if (markers.length < 2 || markers[0][1] !== "1") return [line];
    if (!markers.every((marker, index) => Number(marker[1]) === index + 1)) return [line];

    const expanded: string[] = [];
    const firstIndex = markers[0].index ?? 0;
    const prefix = line.slice(0, firstIndex).trim();
    if (prefix) expanded.push(prefix);
    markers.forEach((marker, index) => {
      const start = (marker.index ?? 0) + marker[0].length;
      const end = index + 1 < markers.length ? (markers[index + 1].index ?? line.length) : line.length;
      expanded.push(`${marker[1]}. ${line.slice(start, end).trim()}`);
    });
    return expanded;
  });

  for (const line of lines) {
    if (codeLines) {
      if (line.trim().startsWith("```")) {
        blocks.push({ type: "code", text: codeLines.join("\n") });
        codeLines = null;
      } else {
        codeLines.push(line);
      }
      continue;
    }
    if (line.trim().startsWith("```")) {
      flushParagraph();
      flushList();
      codeLines = [];
      continue;
    }
    const heading = line.match(/^\s*(#{1,3})\s+(.+)$/);
    if (heading) {
      flushParagraph();
      flushList();
      blocks.push({ type: "heading", level: heading[1].length, text: heading[2] });
      continue;
    }
    const orderedItem = line.match(/^\s*(\d+)[.)]\s+(.+)$/);
    const unorderedItem = line.match(/^\s*[-*•]\s+(.+)$/);
    const item = orderedItem ?? unorderedItem;
    if (item) {
      flushParagraph();
      const ordered = Boolean(orderedItem);
      if (list && list.ordered !== ordered) flushList();
      if (!list) list = { ordered, items: [] };
      list.items.push({
        text: orderedItem ? orderedItem[2] : unorderedItem![1],
        number: orderedItem ? Number(orderedItem[1]) : 0,
      });
      continue;
    }
    if (!line.trim()) {
      flushParagraph();
      flushList();
      continue;
    }
    flushList();
    paragraph.push(line);
  }
  flushParagraph();
  flushList();
  if (codeLines) blocks.push({ type: "code", text: codeLines.join("\n") });

  return (
    <div className="message-content" dir="auto">
      {blocks.map((block, index) => {
        if (block.type === "heading") {
          return block.level === 1 ? (
            <h3 key={index}>{renderInlineMarkdown(block.text)}</h3>
          ) : (
            <h4 key={index}>{renderInlineMarkdown(block.text)}</h4>
          );
        }
        if (block.type === "paragraph") {
          return (
            <p key={index}>
              {block.lines.map((line, lineIndex) => (
                <span key={lineIndex}>
                  {renderInlineMarkdown(line)}
                  {lineIndex < block.lines.length - 1 ? <br /> : null}
                </span>
              ))}
            </p>
          );
        }
        if (block.type === "list") {
          const items = block.items.map((item, itemIndex) => (
            <li key={itemIndex}>{renderInlineMarkdown(item.text)}</li>
          ));
          return block.ordered ? (
            <ol key={index} start={block.items[0]?.number || 1}>{items}</ol>
          ) : (
            <ul key={index}>{items}</ul>
          );
        }
        return (
          <pre key={index}>
            <code>{block.text}</code>
          </pre>
        );
      })}
    </div>
  );
}

function ChatMessage({
  role,
  content,
  sources,
}: {
  role: "user" | "assistant";
  content: string;
  sources?: AgentSource[] | null;
}) {
  const isAssistant = role === "assistant";
  return (
    <article className={`chat-message ${isAssistant ? "chat-message--assistant" : "chat-message--user"}`}>
      <div className="chat-message-card" dir="auto">
        <div className="chat-message-label">{isAssistant ? "SmartCampus AI" : "Vous"}</div>
        <MessageContent content={content} />
        {isAssistant ? <AssistantSources sources={sources} /> : null}
      </div>
    </article>
  );
}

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
  const fallbackSourceName = (source: AgentSource) => {
    const labels: Record<string, string> = {
      document_passage: "Document officiel",
      formation: "Formation du catalogue",
      tuition_fee: "Tarif du catalogue",
      tuition_fees: "Tarif du catalogue",
      admission_conditions: "Conditions d'admission",
      program: "Programme",
      institution: "Établissement",
    };
    const typeLabel = labels[source.type ?? ""] ?? "Source";
    return source.id != null ? `${typeLabel} #${source.id}` : typeLabel;
  };
  if (safeSources.length === 0) {
    return (
      <p className="assistant-sources assistant-sources--empty">
        Aucune source documentaire n’a été associée à cette réponse.
      </p>
    );
  }
  return (
    <details className="assistant-sources">
      <summary>Sources utilisées ({safeSources.length})</summary>
      {safeSources.length === 0 ? (
        <p>Aucune source officielle citée.</p>
      ) : (
        <ul>
          {safeSources.map((source, index) => (
            <li key={`${source.type ?? "source"}-${source.id ?? index}-${index}`}>
              <strong>
                {source.citation ? `[${source.citation}] ` : ""}
                {source.title?.trim() || source.name?.trim() || source.code?.trim() || fallbackSourceName(source)}
              </strong>
              {source.is_demo ? <small> · Données fictives de démonstration</small> : null}
              {(source.page !== undefined && source.page !== null) || source.section ? (
                <span>
                  {source.page != null ? ` · p. ${source.page}` : ""}
                  {source.section ? ` · ${source.section}` : ""}
                </span>
              ) : null}
              {source.institution && <span> · {source.institution}</span>}
              {source.consulted_on && <span> · consulté le {source.consulted_on}</span>}
              {source.source_url ? (
                <span>
                  {" · "}
                  <a href={source.source_url} target="_blank" rel="noreferrer">
                    Source officielle
                  </a>
                </span>
              ) : null}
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
    [0, 502, 503, 504].includes(cause.status)
  );
}

/** A message the visitor can act on, instead of a raw API error. */
function describeServiceError(cause: unknown, fallback: string): string {
  if (cause instanceof ApiError || cause instanceof AuthApiError) {
    if (cause.status === 0) {
      return "Le serveur SmartCampus ne répond pas. Vérifiez qu’il est démarré, puis réessayez.";
    }
    if (cause.status === 504) {
      return "L’assistant a mis trop de temps à répondre. Réessayez dans un instant.";
    }
    if (cause.status === 502 || cause.status === 503) {
      return "L’assistant est momentanément indisponible. Réessayez dans un instant.";
    }
    if (cause.status === 429) {
      return cause.message.includes("message limit")
        ? "Vous avez atteint la limite de messages. Supprimez cette session pour en ouvrir une nouvelle."
        : "Trop de demandes à la fois. Patientez quelques secondes, puis réessayez.";
    }
  }
  return cause instanceof Error ? cause.message : fallback;
}

/** A retried question is stored again by the API: show it only once. */
function withoutRepeatedQuestions<T extends { role: string; content: string }>(messages: T[]): T[] {
  return messages.filter((message, index) => {
    const next = messages[index + 1];
    return !(message.role === "user" && next?.role === "user" && next.content === message.content);
  });
}

function takeFirstQuestion(): string {
  const question = sessionStorage.getItem(FIRST_QUESTION_KEY) ?? "";
  sessionStorage.removeItem(FIRST_QUESTION_KEY);
  return question.trim();
}

// ---------------------------------------------------------------------------
// Guest Visitor Chat (Free access without account)
// ---------------------------------------------------------------------------

const VISITOR_SUGGESTIONS = [
  "Quelles formations propose l’IIT ?",
  "Quels sont les frais de scolarité ?",
  "Comment poursuivre après une licence ?",
];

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
  const [notice, setNotice] = useState("");
  const [retryAvailable, setRetryAvailable] = useState(false);
  const threadRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const thread = threadRef.current;
    if (thread && messages.length > 0) {
      thread.scrollTo({ top: thread.scrollHeight, behavior: "smooth" });
    }
  }, [messages, busy]);

  function storeSession(next: VisitorSession) {
    sessionStorage.setItem(VISITOR_STORAGE_KEY, JSON.stringify(next));
    setSession(next);
  }

  function clearSession() {
    sessionStorage.removeItem(VISITOR_STORAGE_KEY);
    setSession(null);
    setMessages([]);
  }

  async function openSession(): Promise<VisitorSession> {
    const created = await createVisitorSession();
    storeSession(created);
    return created;
  }

  /** Sends a question; opens the temporary session on first use or after expiry. */
  async function sendVisitorText(text: string, current: VisitorSession | null = session) {
    if (!text || busy) return;
    const draft: VisitorMessage = {
      id: -Date.now(),
      role: "user",
      content: text,
      created_at: new Date().toISOString(),
    };
    let active = current;
    setBusy(true);
    setError("");
    setNotice("");
    setRetryAvailable(false);
    setContent("");
    setMessages((previous) => [...previous, draft]);
    try {
      if (!active) active = await openSession();
      let reply;
      try {
        reply = await agentChatInVisitorSession(active.session_id, active.access_token, text);
      } catch (cause) {
        if (!isSessionGone(cause)) throw cause;
        active = await openSession();
        setMessages([draft]);
        setNotice("Votre session précédente avait expiré. Une nouvelle vient d’être ouverte.");
        reply = await agentChatInVisitorSession(active.session_id, active.access_token, text);
      }
      setMessages(await getVisitorMessages(active.session_id, active.access_token));
      if (reply.messages_remaining !== null) {
        storeSession({ ...active, messages_remaining: reply.messages_remaining });
      }
    } catch (cause) {
      setError(describeServiceError(cause, "Échec d’envoi."));
      setRetryAvailable(isRetryableServiceError(cause));
      setContent(text);
      if (active) {
        getVisitorMessages(active.session_id, active.access_token)
          .then(setMessages)
          .catch(() => undefined);
      } else {
        setMessages((previous) => previous.filter((message) => message.id !== draft.id));
      }
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    const question = takeFirstQuestion();
    async function restore() {
      let restored = readPendingVisitorSession();
      if (restored) {
        setSession(restored);
        try {
          setMessages(await getVisitorMessages(restored.session_id, restored.access_token));
        } catch (cause) {
          if (isSessionGone(cause)) {
            clearSession();
            restored = null;
            if (!question) {
              setNotice("Votre session précédente a expiré. Posez une question pour en ouvrir une nouvelle.");
            }
          } else if (!question) {
            setError(describeServiceError(cause, "Échec de chargement."));
          }
        }
      }
      if (question) await sendVisitorText(question, restored);
    }
    void restore();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function endSession() {
    if (!session) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await deleteVisitorSession(session.session_id, session.access_token);
      clearSession();
    } catch (cause) {
      if (isSessionGone(cause)) {
        clearSession();
      } else {
        setError(describeServiceError(cause, "Échec de suppression."));
      }
    } finally {
      setBusy(false);
    }
  }

  const shownMessages = withoutRepeatedQuestions(messages);

  return (
    <section className="visitor-stage">
      <aside className="visitor-side">
        <CampusOrb thinking={busy} className="side-orb" />
        <div className="side-copy">
          <h1>Parlons de votre orientation</h1>
          <p>Aucun compte nécessaire. Vous pourrez rattacher cette conversation à votre dossier plus tard.</p>
          <div className="button-row">
            <button className="secondary-button" type="button" onClick={() => onRequestAuth("register")}>
              Garder cette conversation
            </button>
          </div>
        </div>
        {session ? (
          <div className="session-meta">
            <p>
              Session temporaire jusqu’au{" "}
              {new Date(session.expires_at).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" })}.{" "}
              {session.messages_remaining} messages restants.
            </p>
            <button className="link-button" type="button" disabled={busy} onClick={endSession}>
              Supprimer la session
            </button>
          </div>
        ) : null}
      </aside>

      <div className="visitor-main">
        <div ref={threadRef} className="chat-thread" aria-live="polite" aria-busy={busy}>
          {shownMessages.length === 0 && !busy ? (
            <div className="chat-empty-state">
              <h2>Que voulez-vous savoir ?</h2>
              <p>Formations, admissions, tarifs, documents officiels.</p>
              <div className="suggestion-chips" aria-label="Exemples de questions">
                {VISITOR_SUGGESTIONS.map((suggestion) => (
                  <button key={suggestion} type="button" onClick={() => void sendVisitorText(suggestion)}>
                    {suggestion}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            shownMessages.map((message) => (
              <ChatMessage
                key={message.id}
                role={message.role}
                content={message.content}
                sources={message.sources}
              />
            ))
          )}
          {busy ? <ThinkingIndicator /> : null}
        </div>

        {notice && <p className="notice-message" role="status">{notice}</p>}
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

        <form
          className="message-form chat-composer"
          onSubmit={(event) => {
            event.preventDefault();
            void sendVisitorText(content.trim());
          }}
        >
          <label className="sr-only" htmlFor="visitor-message">Votre question</label>
          <div className="chat-input-row">
            <textarea
              id="visitor-message"
              rows={1}
              dir="auto"
              maxLength={2000}
              placeholder="Votre question…"
              value={content}
              onChange={(event) => setContent(event.target.value)}
              onKeyDown={(event: KeyboardEvent<HTMLTextAreaElement>) => {
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  event.currentTarget.form?.requestSubmit();
                }
              }}
              required
            />
            <button className="primary-button send-button" disabled={busy || !content.trim()}>
              {busy ? "Envoi…" : "Envoyer"}
            </button>
          </div>
        </form>
      </div>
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
  const threadRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const thread = threadRef.current;
    if (thread && activeConv?.messages.length) {
      thread.scrollTo({ top: thread.scrollHeight, behavior: "smooth" });
    }
  }, [activeConv?.messages, busy]);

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

  useEffect(() => {
    const question = takeFirstQuestion();
    if (question) setMessageText(question);
  }, []);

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
    setMessageText("");
    setActiveConv({
      ...activeConv,
      messages: [
        ...activeConv.messages,
        {
          id: -Date.now(),
          role: "user",
          content: text,
          detected_language: null,
          intent: null,
          sources: null,
          created_at: new Date().toISOString(),
        },
      ],
    });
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
      const [detail, list] = await Promise.all([
        withFreshToken((t) => apiGetConversation(t, activeConv.id)),
        withFreshToken((t) => apiListConversations(t)),
      ]);
      setActiveConv(detail);
      setConversations(list);
    } catch (cause) {
      setError(describeServiceError(cause, "Envoi impossible."));
      setRetryAvailable(isRetryableServiceError(cause));
      setMessageText(text);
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

      {/* Conversations and chat */}
      <section className="panel candidate-chat-panel">
        <div className="candidate-chat-layout">
          <aside className="conversation-sidebar" aria-label="Mes conversations">
            <div className="conversation-sidebar-heading">
              <div>
                <p className="eyebrow">Espace candidat</p>
                <h2>Conversations</h2>
              </div>
              <button
                className="new-conversation-button"
                type="button"
                aria-label="Nouvelle conversation"
                title="Nouvelle conversation"
                disabled={busy}
                onClick={handleNewConversation}
              >
                +
              </button>
            </div>
            {conversations.length === 0 ? (
              <div className="conversation-list-empty">
                <p>Vos conversations apparaîtront ici.</p>
                <button className="secondary-button" type="button" disabled={busy} onClick={handleNewConversation}>
                  Créer la première
                </button>
              </div>
            ) : (
              <div className="conversation-list">
                {conversations.map((conversation) => (
                  <button
                    key={conversation.id}
                    type="button"
                    className={
                      activeConv?.id === conversation.id
                        ? "conversation-item conversation-item--active"
                        : "conversation-item"
                    }
                    aria-current={activeConv?.id === conversation.id ? "page" : undefined}
                    onClick={() => openConversation(conversation.id)}
                    disabled={busy}
                  >
                    <span className="conversation-item-title">
                      {conversation.title || `Conversation #${conversation.id}`}
                    </span>
                    <span className="conversation-count" aria-label={`${conversation.message_count} messages`}>
                      {conversation.message_count}
                    </span>
                  </button>
                ))}
              </div>
            )}
            <div className="conversation-sidebar-note">
              Les réponses s’appuient sur le catalogue et les documents disponibles.
            </div>
          </aside>

          <div className="candidate-chat-main">
            {activeConv ? (
              <>
                <header className="chat-main-header">
                  <div>
                    <p className="eyebrow">Assistant d’orientation</p>
                    <h1>{activeConv.title || "Votre conversation"}</h1>
                    <p className="chat-header-subtitle">
                      Bonjour {user?.full_name?.split(" ")[0]}. Posez votre question en français, en arabe ou en Arabizi.
                      {activeConv.visitor_session_id ? " Conversation invitée associée à votre compte." : ""}
                    </p>
                  </div>
                  <button
                    type="button"
                    className="link-button delete-conversation-button"
                    disabled={busy}
                    onClick={() => handleDeleteConversation(activeConv.id)}
                  >
                    Supprimer
                  </button>
                </header>

                <div ref={threadRef} className="chat-thread" aria-live="polite" aria-busy={busy}>
                  {activeConv.messages.length === 0 ? (
                    <div className="chat-empty-state">
                      <CampusOrb className="empty-orb" />
                      <h2>Comment puis-je vous aider ?</h2>
                      <p>Demandez des informations sur les formations, les tarifs ou les conditions d’admission.</p>
                      <div className="suggestion-chips" aria-label="Exemples de questions">
                        <button type="button" onClick={() => setMessageText("Quelles formations propose l’IIT ?")}>Quelles formations propose l’IIT ?</button>
                        <button type="button" onClick={() => setMessageText("Que puis-je faire après ma licence ?")}>Que puis-je faire après ma licence ?</button>
                        <button type="button" onClick={() => setMessageText("Comment candidater ?")}>Comment candidater ?</button>
                      </div>
                    </div>
                  ) : (
                    withoutRepeatedQuestions(activeConv.messages).map((message) => (
                      <ChatMessage
                        key={message.id}
                        role={message.role}
                        content={message.content}
                        sources={message.sources}
                      />
                    ))
                  )}
                  {busy ? <ThinkingIndicator /> : null}
                </div>

                <form className="message-form chat-composer" onSubmit={handleSendMessage}>
                  <label htmlFor="candidate-message">Votre question</label>
                  <div className="chat-input-row">
                    <textarea
                      id="candidate-message"
                      maxLength={4000}
                      placeholder="Ex. J’ai une licence en mécanique. Quelles options sont possibles à l’IIT ?"
                      value={messageText}
                      onChange={(e) => setMessageText(e.target.value)}
                      onKeyDown={(event: KeyboardEvent<HTMLTextAreaElement>) => {
                        if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                          event.preventDefault();
                          event.currentTarget.form?.requestSubmit();
                        }
                      }}
                      required
                    />
                    <button
                      className="primary-button send-button"
                      disabled={busy || !messageText.trim()}
                    >
                      {busy ? "Envoi…" : "Envoyer"}
                    </button>
                  </div>
                  <p className="composer-hint">Entrée pour envoyer · Maj + Entrée pour une nouvelle ligne</p>
                </form>
              </>
            ) : (
              <div className="chat-empty-state new-chat-empty-state">
                <CampusOrb className="empty-orb" />
                <h1>Commencez une conversation</h1>
                <p>Créez une conversation pour poser vos questions à l’assistant SmartCampus.</p>
                <button className="primary-button" type="button" disabled={busy} onClick={handleNewConversation}>
                  Nouvelle conversation
                </button>
              </div>
            )}
          </div>
        </div>
      </section>

      {/* Candidate Profile & Personalized Orientation Section */}
      {profile && (
        <section className="panel orientation-profile-panel">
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
      <main className="page-shell candidate-page-shell">
        <p>Chargement…</p>
      </main>
    );
  }

  return (
    <main className="page-shell candidate-page-shell">
      <div className="top-bar">
        <BrandLink />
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
