"""Integration tests for claiming a guest conversation into a candidate account (Task 1)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select

from app.auth.password import hash_password
from app.models import (
    AppUser,
    CandidateProfile,
    Conversation,
    ConversationMessage,
    Role,
    VisitorSession,
)
from app.services.visitor_sessions import add_assistant_message


def _create_guest_with_messages(client, db_session) -> dict:
    created = client.post("/api/visitor-sessions")
    assert created.status_code == 201
    session_data = created.json()
    sid = session_data["session_id"]
    headers = {"Authorization": f"Bearer {session_data['access_token']}"}

    r1 = client.post(
        f"/api/visitor-sessions/{sid}/messages",
        headers=headers,
        json={"content": "Bonjour, je cherche une licence en informatique."},
    )
    assert r1.status_code == 201

    add_assistant_message(
        db_session,
        UUID(sid),
        "Bonjour ! L'IIT propose plusieurs parcours en informatique.",
    )

    r2 = client.post(
        f"/api/visitor-sessions/{sid}/messages",
        headers=headers,
        json={"content": "Quels sont les frais d'inscription ?"},
    )
    assert r2.status_code == 201
    return session_data


def test_claim_requires_explicit_consent_and_ownership_verification(client, db_session) -> None:
    guest = _create_guest_with_messages(client, db_session)

    # Visitor creates a candidate account; session is NOT auto-claimed silently.
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "visitor.becomes.cand@example.com",
            "full_name": "Youssef Trabelsi",
            "password": "PasswordSuperSafe1!",
        },
    )
    assert reg.status_code == 201
    cand_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    cand_id = reg.json()["user"]["id"]

    assert client.get("/api/v1/conversations", headers=cand_headers).json() == []

    # 1. Refusing explicit consent (consent=False) is rejected
    no_consent = client.post(
        "/api/v1/conversations/claim-visitor-session",
        headers=cand_headers,
        json={
            "visitor_session_id": guest["session_id"],
            "visitor_access_token": guest["access_token"],
            "consent": False,
        },
    )
    assert no_consent.status_code == 400

    # 2. Wrong visitor_access_token fails ownership check (403)
    wrong_owner = client.post(
        "/api/v1/conversations/claim-visitor-session",
        headers=cand_headers,
        json={
            "visitor_session_id": guest["session_id"],
            "visitor_access_token": "not-the-real-visitor-token",
            "consent": True,
        },
    )
    assert wrong_owner.status_code == 403

    # 3. Valid ownership + explicit consent succeeds and preserves all messages in order
    claimed = client.post(
        "/api/v1/conversations/claim-visitor-session",
        headers=cand_headers,
        json={
            "visitor_session_id": guest["session_id"],
            "visitor_access_token": guest["access_token"],
            "consent": True,
        },
    )
    assert claimed.status_code == 201
    body = claimed.json()
    assert body["already_claimed"] is False
    assert body["messages_imported"] == 3
    conv = body["conversation"]
    assert conv["candidate_id"] == cand_id
    assert conv["visitor_session_id"] == guest["session_id"]
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant", "user"]
    assert conv["messages"][0]["content"] == "Bonjour, je cherche une licence en informatique."
    assert conv["messages"][2]["content"] == "Quels sont les frais d'inscription ?"

    # Profile exists for the candidate
    assert (
        db_session.scalar(
            select(CandidateProfile).where(CandidateProfile.user_id == cand_id)
        )
        is not None
    )

    # 4. Idempotent repeat claim by the SAME candidate returns 200 without duplicating messages
    repeat = client.post(
        "/api/v1/conversations/claim-visitor-session",
        headers=cand_headers,
        json={
            "visitor_session_id": guest["session_id"],
            "visitor_access_token": guest["access_token"],
            "consent": True,
        },
    )
    assert repeat.status_code == 200
    assert repeat.json()["already_claimed"] is True
    assert repeat.json()["messages_imported"] == 0
    assert len(repeat.json()["conversation"]["messages"]) == 3

    # 5. Another candidate cannot claim the already-claimed session (409)
    other = client.post(
        "/api/v1/auth/register",
        json={
            "email": "other.cand@example.com",
            "full_name": "Autre Candidat",
            "password": "PasswordSuperSafe2!",
        },
    ).json()
    conflict = client.post(
        "/api/v1/conversations/claim-visitor-session",
        headers={"Authorization": f"Bearer {other['access_token']}"},
        json={
            "visitor_session_id": guest["session_id"],
            "visitor_access_token": guest["access_token"],
            "consent": True,
        },
    )
    assert conflict.status_code == 409

    # 6. Deleting/purging the temporary visitor_session keeps the permanent conversation & messages
    vs = db_session.get(VisitorSession, UUID(guest["session_id"]))
    assert vs is not None
    db_session.delete(vs)
    db_session.flush()
    db_session.expire_all()

    persisted = client.get(
        f"/api/v1/conversations/{conv['id']}",
        headers=cand_headers,
    )
    assert persisted.status_code == 200
    assert persisted.json()["visitor_session_id"] is None
    assert len(persisted.json()["messages"]) == 3


def test_existing_candidate_login_can_claim_guest_session(client, db_session) -> None:
    # Existing candidate account created earlier
    client.post(
        "/api/v1/auth/register",
        json={
            "email": "existing@example.com",
            "full_name": "Sarra Gharbi",
            "password": "ExistingPassword123!",
        },
    )

    # Later, visits without logging in and chats as a guest
    guest = _create_guest_with_messages(client, db_session)

    # Decides to log in and then explicitly claims the guest session
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "existing@example.com", "password": "ExistingPassword123!"},
    )
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    claimed = client.post(
        "/api/v1/conversations/claim-visitor-session",
        headers=headers,
        json={
            "visitor_session_id": guest["session_id"],
            "visitor_access_token": guest["access_token"],
            "consent": True,
        },
    )
    assert claimed.status_code == 201
    assert claimed.json()["messages_imported"] == 3

    # Can continue adding messages to the permanent conversation
    follow_up = client.post(
        f"/api/v1/conversations/{claimed.json()['conversation']['id']}/messages",
        headers=headers,
        json={"content": "Merci, je souhaite me préinscrire."},
    )
    assert follow_up.status_code == 201
    assert (
        len(
            db_session.scalars(
                select(ConversationMessage).where(
                    ConversationMessage.conversation_id
                    == claimed.json()["conversation"]["id"]
                )
            ).all()
        )
        == 4
    )


def test_expired_session_and_responsible_cannot_claim(client, db_session) -> None:
    guest = _create_guest_with_messages(client, db_session)
    vs = db_session.get(VisitorSession, UUID(guest["session_id"]))
    assert vs is not None
    vs.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.flush()

    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "late.cand@example.com",
            "full_name": "Late Candidate",
            "password": "LatePassword123!",
        },
    )
    cand_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    expired_resp = client.post(
        "/api/v1/conversations/claim-visitor-session",
        headers=cand_headers,
        json={
            "visitor_session_id": guest["session_id"],
            "visitor_access_token": guest["access_token"],
            "consent": True,
        },
    )
    assert expired_resp.status_code == 410

    # Responsable cannot claim a visitor session (403)
    role = db_session.scalar(select(Role).where(Role.code == "responsable"))
    staff = AppUser(
        email="staff.noclaim@example.com",
        full_name="Staff NoClaim",
        password_hash=hash_password("StaffPassword123!"),
        role_id=role.id,
        is_active=True,
    )
    db_session.add(staff)
    db_session.flush()
    staff_token = client.post(
        "/api/v1/auth/login",
        json={"email": "staff.noclaim@example.com", "password": "StaffPassword123!"},
    ).json()["access_token"]

    fresh_guest = client.post("/api/visitor-sessions").json()
    forbidden = client.post(
        "/api/v1/conversations/claim-visitor-session",
        headers={"Authorization": f"Bearer {staff_token}"},
        json={
            "visitor_session_id": fresh_guest["session_id"],
            "visitor_access_token": fresh_guest["access_token"],
            "consent": True,
        },
    )
    assert forbidden.status_code == 403
