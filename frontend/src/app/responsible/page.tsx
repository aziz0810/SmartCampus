"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";

import {
  apiAdminListUsers,
  apiAdminToggleUserStatus,
  apiGetCandidateForStaff,
  apiListCandidatesForStaff,
  apiResponsibleMe,
  AuthApiError,
  CandidateProfileOut,
  CandidateSummaryForStaff,
  UserOut,
} from "@/lib/authApi";
import { useAuth } from "@/lib/authContext";

function ResponsibleLoginForm() {
  const { login } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await login(email, password);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Erreur de connexion.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel">
      <p className="eyebrow">Espace responsable</p>
      <h1>Connexion requise</h1>
      <p>
        Cet espace est réservé aux responsables (académique, entretien,
        direction, administration).
      </p>
      <form className="auth-form" onSubmit={handleSubmit}>
        <div className="form-field">
          <label htmlFor="resp-email">Email professionnel</label>
          <input
            id="resp-email"
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </div>
        <div className="form-field">
          <label htmlFor="resp-password">Mot de passe</label>
          <input
            id="resp-password"
            type="password"
            required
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
            {busy ? "Connexion…" : "Se connecter"}
          </button>
        </div>
      </form>
    </section>
  );
}

function ResponsibleDashboard() {
  const { logout, withFreshToken } = useAuth();
  const [staffUser, setStaffUser] = useState<UserOut | null>(null);
  const [candidates, setCandidates] = useState<CandidateSummaryForStaff[]>([]);
  const [selectedCandidate, setSelectedCandidate] =
    useState<CandidateProfileOut | null>(null);
  const [allUsers, setAllUsers] = useState<UserOut[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const loadData = useCallback(async () => {
    try {
      const me = await withFreshToken((t) => apiResponsibleMe(t));
      setStaffUser(me);
      if (me.effective_permissions.length > 0) {
        const list = await withFreshToken((t) => apiListCandidatesForStaff(t));
        setCandidates(list);
      }
      if (me.effective_permissions.includes("administration")) {
        const users = await withFreshToken((t) => apiAdminListUsers(t));
        setAllUsers(users);
      }
    } catch (cause) {
      setError(cause instanceof AuthApiError ? cause.message : "Erreur API.");
    }
  }, [withFreshToken]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  async function inspectCandidate(candidateId: number) {
    setBusy(true);
    setError("");
    try {
      const profile = await withFreshToken((t) =>
        apiGetCandidateForStaff(t, candidateId),
      );
      setSelectedCandidate(profile);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Erreur.");
    } finally {
      setBusy(false);
    }
  }

  async function toggleStatus(target: UserOut) {
    setBusy(true);
    setError("");
    try {
      const updated = await withFreshToken((t) =>
        apiAdminToggleUserStatus(t, target.id, !target.is_active),
      );
      setAllUsers((prev) =>
        prev.map((u) => (u.id === updated.id ? updated : u)),
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Action refusée.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="workspace-grid">
      <section className="panel">
        <div className="top-bar">
          <div>
            <p className="eyebrow">Espace responsable</p>
            <h1>Portail de suivi</h1>
          </div>
          <button className="secondary-button" onClick={() => logout()}>
            Se déconnecter
          </button>
        </div>

        {staffUser && (
          <div className="session-meta">
            <strong>{staffUser.full_name}</strong> ({staffUser.email}) · Rôle :{" "}
            <code>{staffUser.role}</code> · Permissions :{" "}
            {staffUser.effective_permissions.length > 0
              ? staffUser.effective_permissions.join(", ")
              : "Aucune permission attribuée"}
          </div>
        )}

        {error && (
          <p className="error-message" role="alert">
            {error}
          </p>
        )}

        <h2 style={{ marginTop: "1.5rem" }}>Candidats inscrits</h2>
        {candidates.length === 0 ? (
          <p>Aucun candidat accessible dans votre périmètre.</p>
        ) : (
          <div className="message-list">
            {candidates.map((c) => (
              <article className="message top-bar" key={c.user_id}>
                <div>
                  <strong>{c.full_name}</strong> ({c.email})
                  <p>
                    Niveau : {c.academic_level || "Non renseigné"} ·{" "}
                    {c.conversation_count} conversation(s)
                  </p>
                </div>
                <button
                  className="secondary-button"
                  disabled={busy}
                  onClick={() => inspectCandidate(c.user_id)}
                >
                  Consulter
                </button>
              </article>
            ))}
          </div>
        )}

        {selectedCandidate && (
          <div className="claim-banner" style={{ marginTop: "1rem" }}>
            <div>
              <strong>Dossier : {selectedCandidate.full_name}</strong>
              <p>
                Email : {selectedCandidate.email} · Niveau :{" "}
                {selectedCandidate.academic_level || "—"} · Objectif :{" "}
                {selectedCandidate.career_goal || "—"}
              </p>
            </div>
          </div>
        )}
      </section>

      {staffUser?.effective_permissions.includes("administration") && (
        <section className="panel">
          <p className="eyebrow">Administration</p>
          <h2>Gestion des comptes</h2>
          <div className="message-list">
            {allUsers.map((u) => (
              <article className="message top-bar" key={u.id}>
                <div>
                  <strong>{u.full_name}</strong> ({u.email}) —{" "}
                  <code>{u.role}</code>{" "}
                  <span>{u.is_active ? "· Actif" : "· Désactivé"}</span>
                </div>
                {u.id !== staffUser.id && (
                  <button
                    className="secondary-button"
                    disabled={busy}
                    onClick={() => toggleStatus(u)}
                  >
                    {u.is_active ? "Désactiver" : "Activer"}
                  </button>
                )}
              </article>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

export default function ResponsiblePage() {
  const { user, logout, isLoading } = useAuth();

  if (isLoading) {
    return (
      <main className="page-shell">
        <Link href="/" className="back-link">
          ← Accueil
        </Link>
        <p>Chargement…</p>
      </main>
    );
  }

  if (!user) {
    return (
      <main className="page-shell">
        <Link href="/" className="back-link">
          ← Accueil
        </Link>
        <ResponsibleLoginForm />
      </main>
    );
  }

  if (user.canonical_role !== "responsable") {
    return (
      <main className="page-shell">
        <Link href="/" className="back-link">
          ← Accueil
        </Link>
        <section className="panel">
          <p className="eyebrow">Accès refusé (403)</p>
          <h1>Réservé aux responsables</h1>
          <p>
            Votre compte (<strong>{user.email}</strong>) a le rôle{" "}
            <code>{user.role}</code> et n’est pas autorisé à accéder au portail
            responsable.
          </p>
          <div className="button-row">
            <Link href="/candidate" className="primary-button">
              Aller à l’espace candidat
            </Link>
            <button className="secondary-button" onClick={() => logout()}>
              Se déconnecter
            </button>
          </div>
        </section>
      </main>
    );
  }

  return (
    <main className="page-shell">
      <Link href="/" className="back-link">
        ← Accueil
      </Link>
      <ResponsibleDashboard />
    </main>
  );
}
