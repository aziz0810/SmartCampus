"""Tests for predefined agent tool & source configuration API and runtime enforcement (Task 2)."""

from __future__ import annotations

import json

from sqlalchemy import select

from app.auth.password import hash_password
from app.models import AppUser, Formation, Institution, Role, StaffPermission


def _create_staff_user(
    db_session, *, email: str, permissions: list[str], password: str = "StaffCfg123!"
) -> AppUser:
    role = db_session.scalar(select(Role).where(Role.code == "responsable"))
    inst = db_session.scalar(select(Institution).where(Institution.code == "IIT-CFG"))
    if inst is None:
        inst = Institution(code="IIT-CFG", name="IIT Config")
        db_session.add(inst)
        db_session.flush()

    user = AppUser(
        email=email,
        full_name="Staff Config",
        password_hash=hash_password(password),
        role_id=role.id,
        institution_id=inst.id,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    for p in permissions:
        db_session.add(
            StaffPermission(user_id=user.id, permission=p, institution_id=inst.id)
        )
    db_session.flush()
    return user


def test_agent_config_permissions_and_validation(make_agent_client, db_session) -> None:
    client, _ = make_agent_client([])

    # 1. Anonymous & Candidate cannot access agent-config
    assert client.get("/api/v1/responsible/agent-config").status_code == 401
    cand = client.post(
        "/api/v1/auth/register",
        json={
            "email": "cfg.cand@example.com",
            "full_name": "Cand Cfg",
            "password": "PasswordCfg123!",
        },
    ).json()
    h_cand = {"Authorization": f"Bearer {cand['access_token']}"}
    assert client.get("/api/v1/responsible/agent-config", headers=h_cand).status_code == 403

    # 2. Entretien-only staff can READ config (200) but cannot MODIFY it (403)
    _create_staff_user(db_session, email="cfg.ent@example.com", permissions=["entretien"])
    ent_token = client.post(
        "/api/v1/auth/login",
        json={"email": "cfg.ent@example.com", "password": "StaffCfg123!"},
    ).json()["access_token"]
    h_ent = {"Authorization": f"Bearer {ent_token}"}

    cfg = client.get("/api/v1/responsible/agent-config", headers=h_ent)
    assert cfg.status_code == 200
    assert len(cfg.json()["sources"]) >= 5
    assert len(cfg.json()["tools"]) >= 9
    assert (
        client.put(
            "/api/v1/responsible/agent-config/sources/catalog_demo",
            headers=h_ent,
            json={"is_enabled": False},
        ).status_code
        == 403
    )

    # 3. Direction / Administration staff can update sources & tools, within security bounds
    _create_staff_user(db_session, email="cfg.dir@example.com", permissions=["direction"])
    dir_token = client.post(
        "/api/v1/auth/login",
        json={"email": "cfg.dir@example.com", "password": "StaffCfg123!"},
    ).json()["access_token"]
    h_dir = {"Authorization": f"Bearer {dir_token}"}

    # Unknown tool / source -> 404
    assert (
        client.put(
            "/api/v1/responsible/agent-config/sources/nonexistent",
            headers=h_dir,
            json={"is_enabled": False},
        ).status_code
        == 404
    )
    assert (
        client.put(
            "/api/v1/responsible/agent-config/tools/nonexistent",
            headers=h_dir,
            json={"is_enabled": False},
        ).status_code
        == 404
    )

    # Cannot grant candidate-only tool to visitor (422)
    assert (
        client.put(
            "/api/v1/responsible/agent-config/tools/create_preregistration_draft",
            headers=h_dir,
            json={"is_enabled": True, "allowed_actors": ["visitor", "candidat"]},
        ).status_code
        == 422
    )


def test_source_and_tool_config_changes_are_enforced_at_runtime(
    make_agent_client, db_session
) -> None:
    iit = Institution(code="IIT-LIVE", name="IIT Live")
    isb = Institution(code="ISB-LIVE", name="ISB Live")
    db_session.add_all([iit, isb])
    db_session.flush()
    f_official = Formation(
        institution_id=iit.id,
        code="lic-off-live",
        name="Licence Officielle IIT",
        kind="licence",
        is_demo=False,
    )
    f_demo = Formation(
        institution_id=iit.id,
        code="ing-demo-live",
        name="Cycle Demo IIT",
        kind="ingenieur",
        is_demo=True,
    )
    f_isb = Formation(
        institution_id=isb.id,
        code="lic-isb-live",
        name="Licence Management ISB",
        kind="licence",
        is_demo=False,
    )
    db_session.add_all([f_official, f_demo, f_isb])
    db_session.flush()

    _create_staff_user(db_session, email="cfg.admin@example.com", permissions=["administration"])

    search_plan = json.dumps(
        {
            "detected_language": "fr",
            "intent": "catalog_info",
            "tool_calls": [{"tool": "search_formations", "arguments": {}}],
        }
    )
    client, provider = make_agent_client(
        [search_plan, "Résultat 1", search_plan, "Résultat 2", search_plan, "Outil désactivé."]
    )

    admin_token = client.post(
        "/api/v1/auth/login",
        json={"email": "cfg.admin@example.com", "password": "StaffCfg123!"},
    ).json()["access_token"]
    h_admin = {"Authorization": f"Bearer {admin_token}"}

    # 1. Disable demo source & ISB source -> only official IIT formation remains visible to agent
    assert (
        client.put(
            "/api/v1/responsible/agent-config/sources/catalog_demo",
            headers=h_admin,
            json={"is_enabled": False},
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/api/v1/responsible/agent-config/sources/institution_isb",
            headers=h_admin,
            json={"is_enabled": False},
        ).status_code
        == 200
    )

    r1 = client.post("/api/v1/agent/chat", json={"message": "Quelles formations avez-vous ?"})
    assert r1.status_code == 200
    synth1 = provider.calls[1][1]["content"]
    assert "Licence Officielle IIT" in synth1
    assert "Cycle Demo IIT" not in synth1
    assert "Licence Management ISB" not in synth1

    # 2. Restrict search_formations to 'candidat' only -> visitor denied, candidate allowed
    assert (
        client.put(
            "/api/v1/responsible/agent-config/tools/search_formations",
            headers=h_admin,
            json={"is_enabled": True, "allowed_actors": ["candidat"]},
        ).status_code
        == 200
    )
    visitor_tool_names = {t["name"] for t in client.get("/api/v1/agent/tools").json()}
    assert "search_formations" not in visitor_tool_names

    r2 = client.post("/api/v1/agent/chat", json={"message": "Cherche des formations"})
    assert r2.status_code == 200
    assert r2.json()["tool_calls"][0]["status"] == "denied"

    # 3. Disable search_formations completely -> even candidate gets denied
    assert (
        client.put(
            "/api/v1/responsible/agent-config/tools/search_formations",
            headers=h_admin,
            json={"is_enabled": False, "allowed_actors": ["visitor", "candidat", "responsable"]},
        ).status_code
        == 200
    )
    cand = client.post(
        "/api/v1/auth/register",
        json={
            "email": "cfg.live.cand@example.com",
            "full_name": "Cand Live",
            "password": "PasswordLive123!",
        },
    ).json()
    r3 = client.post(
        "/api/v1/agent/chat",
        headers={"Authorization": f"Bearer {cand['access_token']}"},
        json={"message": "Cherche des formations"},
    )
    assert r3.status_code == 200
    assert r3.json()["tool_calls"][0]["status"] == "denied"
