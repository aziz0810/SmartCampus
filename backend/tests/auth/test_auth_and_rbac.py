"""Tests for authentication, Argon2 hashing, token rotation, RBAC, and free visitor access."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.auth.jwt import create_access_token
from app.auth.password import hash_password, verify_password
from app.llm.base import ProviderReply, TokenUsage
from app.llm.router import get_chat_service
from app.llm.service import ChatService
from app.main import app
from app.models import AppUser, Institution, Role, StaffPermission


def _register_candidate(client, email="cand1@example.com", name="Amina Ben Salah", password="StrongPassword123!"):
    return client.post(
        "/api/v1/auth/register",
        json={"email": email, "full_name": name, "password": password},
    )


def _create_staff(
    db_session,
    *,
    email: str,
    role_code: str = "responsable",
    permissions: list[str] | None = None,
    institution_code: str = "IIT-TEST",
    password: str = "StaffSecretPass123!",
    is_active: bool = True,
) -> AppUser:
    role = db_session.scalar(select(Role).where(Role.code == role_code))
    if role is None:
        role = Role(code=role_code, name=role_code.title())
        db_session.add(role)
        db_session.flush()

    inst = db_session.scalar(select(Institution).where(Institution.code == institution_code))
    if inst is None:
        inst = Institution(code=institution_code, name=f"Inst {institution_code}")
        db_session.add(inst)
        db_session.flush()

    user = AppUser(
        email=email,
        full_name="Responsable Test",
        password_hash=hash_password(password),
        role_id=role.id,
        institution_id=inst.id,
        is_active=is_active,
    )
    db_session.add(user)
    db_session.flush()

    for perm in permissions or []:
        db_session.add(
            StaffPermission(user_id=user.id, permission=perm, institution_id=inst.id)
        )
    db_session.flush()
    return user


def test_argon2_password_hashing_and_verification() -> None:
    hashed = hash_password("SecretMotDePasse123")
    assert hashed.startswith("$argon2")
    assert hashed != "SecretMotDePasse123"
    assert verify_password("SecretMotDePasse123", hashed) is True
    assert verify_password("WrongPassword", hashed) is False


def test_register_login_refresh_reuse_detection_and_logout(client, db_session) -> None:
    reg = _register_candidate(client)
    assert reg.status_code == 201
    body = reg.json()
    assert body["user"]["canonical_role"] == "candidat"
    assert body["user"]["email"] == "cand1@example.com"
    access = body["access_token"]
    refresh = body["refresh_token"]

    # Password stored hashed, never plaintext
    db_user = db_session.scalar(select(AppUser).where(AppUser.email == "cand1@example.com"))
    assert db_user is not None
    assert db_user.password_hash.startswith("$argon2")

    # Duplicate email rejected
    dup = _register_candidate(client)
    assert dup.status_code == 409

    # /me succeeds with access token
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert me.status_code == 200
    assert me.json()["id"] == body["user"]["id"]

    # Wrong password -> 401
    bad_login = client.post(
        "/api/v1/auth/login",
        json={"email": "cand1@example.com", "password": "wrong-password"},
    )
    assert bad_login.status_code == 401

    # Unknown email -> uniform 401
    unknown_login = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "StrongPassword123!"},
    )
    assert unknown_login.status_code == 401

    # Refresh token rotation
    refreshed = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh})
    assert refreshed.status_code == 200
    new_refresh = refreshed.json()["refresh_token"]
    assert new_refresh != refresh

    # Reusing the old (rotated) refresh token triggers reuse detection and revokes the family
    reused = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh})
    assert reused.status_code == 401
    after_reuse = client.post("/api/v1/auth/refresh", json={"refresh_token": new_refresh})
    assert after_reuse.status_code == 401

    # Fresh login + explicit logout revokes refresh token
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "cand1@example.com", "password": "StrongPassword123!"},
    )
    assert login.status_code == 200
    fresh_refresh = login.json()["refresh_token"]
    out = client.post("/api/v1/auth/logout", json={"refresh_token": fresh_refresh})
    assert out.status_code == 204
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": fresh_refresh}).status_code == 401


def test_expired_jwt_and_inactive_account_are_rejected(client, db_session) -> None:
    reg = _register_candidate(client, email="cand_exp@example.com")
    user_id = reg.json()["user"]["id"]

    expired = create_access_token(
        user_id=user_id,
        role_code="candidat",
        canonical_role="candidat",
        ttl_minutes=-1,
    )
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401

    _create_staff(
        db_session,
        email="inactive.staff@example.com",
        permissions=["academique"],
        is_active=False,
    )
    inactive_login = client.post(
        "/api/v1/auth/login",
        json={"email": "inactive.staff@example.com", "password": "StaffSecretPass123!"},
    )
    assert inactive_login.status_code == 403


def test_role_based_access_control_and_cross_candidate_isolation(client, db_session) -> None:
    # 1. Anonymous visitor gets 401 on protected endpoints
    for path in (
        "/api/v1/auth/me",
        "/api/v1/candidates/me",
        "/api/v1/conversations",
        "/api/v1/candidates",
        "/api/v1/responsible/me",
        "/api/v1/admin/users",
    ):
        assert client.get(path).status_code == 401

    # 2. Candidate A & B
    cand_a = _register_candidate(client, email="canda@example.com").json()
    cand_b = _register_candidate(client, email="candb@example.com").json()
    h_a = {"Authorization": f"Bearer {cand_a['access_token']}"}
    h_b = {"Authorization": f"Bearer {cand_b['access_token']}"}

    # Candidate can read/update own profile & create conversation
    assert client.get("/api/v1/candidates/me", headers=h_a).status_code == 200
    patched = client.patch(
        "/api/v1/candidates/me",
        headers=h_a,
        json={"academic_level": "Terminale Math", "career_goal": "Ingénieur IA"},
    )
    assert patched.status_code == 200
    assert patched.json()["academic_level"] == "Terminale Math"

    conv = client.post("/api/v1/conversations", headers=h_a, json={"title": "Ma conv"}).json()
    conv_id = conv["id"]

    # Candidate B cannot read, append to, or delete Candidate A's conversation (404 to hide existence)
    assert client.get(f"/api/v1/conversations/{conv_id}", headers=h_b).status_code == 404
    assert (
        client.post(
            f"/api/v1/conversations/{conv_id}/messages",
            headers=h_b,
            json={"content": "pirate"},
        ).status_code
        == 404
    )
    assert client.delete(f"/api/v1/conversations/{conv_id}", headers=h_b).status_code == 404

    # Candidate is forbidden (403) from staff & admin endpoints
    assert client.get("/api/v1/responsible/me", headers=h_a).status_code == 403
    assert client.get("/api/v1/candidates", headers=h_a).status_code == 403
    assert client.get("/api/v1/admin/users", headers=h_a).status_code == 403

    # 3. Academic Responsable (without administration permission)
    _create_staff(
        db_session,
        email="acad.staff@example.com",
        permissions=["academique"],
    )
    staff_login = client.post(
        "/api/v1/auth/login",
        json={"email": "acad.staff@example.com", "password": "StaffSecretPass123!"},
    )
    assert staff_login.status_code == 200
    h_staff = {"Authorization": f"Bearer {staff_login.json()['access_token']}"}

    assert client.get("/api/v1/responsible/me", headers=h_staff).status_code == 200
    cand_list = client.get("/api/v1/candidates", headers=h_staff)
    assert cand_list.status_code == 200
    assert any(c["email"] == "canda@example.com" for c in cand_list.json())

    # Academic responsable is forbidden from candidate-only endpoints AND admin-only endpoints
    assert client.get("/api/v1/candidates/me", headers=h_staff).status_code == 403
    assert client.get("/api/v1/conversations", headers=h_staff).status_code == 403
    assert client.get("/api/v1/admin/users", headers=h_staff).status_code == 403

    # 4. Admin Responsable (with administration permission)
    _create_staff(
        db_session,
        email="admin.staff@example.com",
        permissions=["administration"],
    )
    admin_login = client.post(
        "/api/v1/auth/login",
        json={"email": "admin.staff@example.com", "password": "StaffSecretPass123!"},
    )
    assert admin_login.status_code == 200
    h_admin = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}
    users_resp = client.get("/api/v1/admin/users", headers=h_admin)
    assert users_resp.status_code == 200
    assert len(users_resp.json()) >= 4

    # Admin can deactivate Candidate B -> Candidate B can no longer access API or log in
    deact = client.patch(
        f"/api/v1/admin/users/{cand_b['user']['id']}/status",
        headers=h_admin,
        json={"is_active": False},
    )
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False
    assert client.get("/api/v1/auth/me", headers=h_b).status_code == 403


def test_visitors_keep_free_access_to_visitor_sessions_and_chat(client) -> None:
    class _FakeProvider:
        async def chat(self, **kwargs):
            return ProviderReply("Bienvenue à SmartCampus !", TokenUsage(10, 5))

        async def available_models(self, models):
            return {m: True for m in models}

        async def warmup(self, **kwargs):
            return None

        async def close(self):
            return None

    fake_service = ChatService(
        provider=_FakeProvider(),
        system_prompt="system",
        primary_model="qwen3:8b",
        fallback_model="aya",
        temperature=0.2,
        max_output_tokens=256,
        keep_alive="10m",
        retry_backoff_seconds=0,
    )
    app.dependency_overrides[get_chat_service] = lambda: fake_service
    try:
        # Anonymous visitor creates session & writes message without user account
        guest = client.post("/api/visitor-sessions")
        assert guest.status_code == 201
        g = guest.json()
        msg = client.post(
            f"/api/visitor-sessions/{g['session_id']}/messages",
            headers={"Authorization": f"Bearer {g['access_token']}"},
            json={"content": "Quelles formations proposez-vous ?"},
        )
        assert msg.status_code == 201

        # Anonymous visitor calls LLM chat freely without user JWT
        chat = client.post(
            "/api/v1/chat",
            json={"message": "Quelles formations proposez-vous ?"},
        )
        assert chat.status_code == 200
        assert chat.json()["reply"] == "Bienvenue à SmartCampus !"
    finally:
        app.dependency_overrides.pop(get_chat_service, None)
