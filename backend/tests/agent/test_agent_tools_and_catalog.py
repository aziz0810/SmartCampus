"""Tests for tool selection, execution, and grounded catalog API queries (Tasks 1 & 3)."""

from __future__ import annotations

import json
from decimal import Decimal

from sqlalchemy import select

from app.auth.password import hash_password
from app.models import (
    AdmissionCondition,
    AdmissionConditionQualification,
    AppUser,
    Formation,
    Institution,
    Program,
    Qualification,
    Role,
    Specialty,
    StaffPermission,
    TuitionFee,
)


def _seed_catalog(db_session) -> dict:
    iit = db_session.scalar(select(Institution).where(Institution.code == "IIT-AGT"))
    if iit is None:
        iit = Institution(code="IIT-AGT", name="Institut International de Technologie")
        db_session.add(iit)
        db_session.flush()

    formation = Formation(
        institution_id=iit.id,
        code="gl-agt",
        name="Cycle Ingénieur Génie Logiciel",
        kind="ingenieur",
        description="Formation d'ingénieur en développement logiciel et IA.",
        is_demo=True,
        source_note="Donnée de démonstration.",
    )
    db_session.add(formation)
    db_session.flush()

    specialty = Specialty(
        formation_id=formation.id,
        code="gl-ia",
        name="Génie Logiciel & IA",
        is_demo=True,
    )
    db_session.add(specialty)
    db_session.flush()

    program = Program(
        specialty_id=specialty.id,
        academic_year="2026-2027",
        duration_semesters=6,
        is_demo=True,
    )
    fee = TuitionFee(
        formation_id=formation.id,
        academic_year="2026-2027",
        fee_type="annuel",
        amount=Decimal("6800.00"),
        currency="TND",
        is_demo=True,
        source_note="Tarif fictif de démo.",
    )
    qual = Qualification(code="bac-math-agt", name="Baccalauréat Mathématiques", kind="bac")
    db_session.add_all([program, fee, qual])
    db_session.flush()

    cond = AdmissionCondition(
        formation_id=formation.id,
        entry_year=1,
        route="bac",
        min_average=Decimal("12.50"),
        selection_method="étude dossier + entretien",
        academic_year="2026-2027",
        description="Admission sur dossier et entretien.",
        is_demo=True,
    )
    db_session.add(cond)
    db_session.flush()
    db_session.add(
        AdmissionConditionQualification(
            admission_condition_id=cond.id, qualification_id=qual.id
        )
    )
    db_session.flush()
    return {"institution": iit, "formation": formation, "fee": fee, "condition": cond}


def test_agent_selects_catalog_tools_and_grounds_fees_and_admission(
    make_agent_client, db_session
) -> None:
    seeded = _seed_catalog(db_session)
    plan_json = json.dumps(
        {
            "detected_language": "fr",
            "intent": "tuition_fees",
            "tool_calls": [
                {
                    "tool": "get_formation_tuition_fees",
                    "arguments": {"formation_query": "Génie Logiciel"},
                },
                {
                    "tool": "get_formation_admission_conditions",
                    "arguments": {"formation_query": "Génie Logiciel"},
                },
            ],
        }
    )
    final_answer = (
        "D'après le catalogue de démonstration, le Cycle Ingénieur Génie Logiciel "
        "affiche un tarif annuel de 6800.00 TND (2026-2027) et une moyenne minimale de 12.50."
    )
    client, provider = make_agent_client([plan_json, final_answer])

    resp = client.post(
        "/api/v1/agent/chat",
        json={"message": "Quels sont les tarifs et conditions d'admission pour Génie Logiciel ?"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "tuition_fees"
    assert body["grounded"] is True
    assert body["reply"] == final_answer
    assert [tc["tool_name"] for tc in body["tool_calls"]] == [
        "get_formation_tuition_fees",
        "get_formation_admission_conditions",
    ]
    assert all(tc["status"] == "ok" for tc in body["tool_calls"])
    assert any(s["id"] == seeded["formation"].id for s in body["sources"])

    # Verify the exact catalog DB facts reached the synthesis prompt (no invention)
    synthesis_context = json.dumps(provider.calls[1], ensure_ascii=False)
    assert "6800.00" in synthesis_context
    assert "TND" in synthesis_context
    assert "12.50" in synthesis_context
    assert "Baccalauréat Mathématiques" in synthesis_context


def test_unknown_formation_returns_ungrounded_empty_catalog_result(
    make_agent_client, db_session
) -> None:
    _seed_catalog(db_session)
    plan_json = json.dumps(
        {
            "detected_language": "fr",
            "intent": "catalog_info",
            "tool_calls": [
                {"tool": "search_formations", "arguments": {"q": "Aérospatiale Quantique"}}
            ],
        }
    )
    client, provider = make_agent_client(
        [plan_json, "Cette formation n'est pas publiée dans notre catalogue actuel."]
    )
    resp = client.post(
        "/api/v1/agent/chat",
        json={"message": "Avez-vous une formation en Aérospatiale Quantique ?"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["grounded"] is False
    assert body["sources"] == []
    assert body["tool_calls"][0]["status"] == "ok"
    tool_message_text = provider.calls[1][1]["content"]
    assert '"found": false' in tool_message_text


def test_malformed_planner_output_falls_back_gracefully(make_agent_client) -> None:
    client, _ = make_agent_client(["not valid json at all", "Bonjour, comment puis-je aider ?"])
    resp = client.post("/api/v1/agent/chat", json={"message": "Salut"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "general_chat"
    assert body["tool_calls"] == []
    assert body["grounded"] is False


def test_visitor_session_agent_chat_persists_memory_and_uses_catalog_tools(
    make_agent_client, db_session
) -> None:
    _seed_catalog(db_session)
    plan_json = json.dumps(
        {
            "detected_language": "arabizi",
            "intent": "catalog_info",
            "tool_calls": [
                {"tool": "search_formations", "arguments": {"institution": "IIT-AGT"}}
            ],
        }
    )
    client, _ = make_agent_client(
        [plan_json, "IIT-AGT propose le Cycle Ingénieur Génie Logiciel."]
    )
    created = client.post("/api/visitor-sessions").json()
    sid = created["session_id"]
    headers = {"Authorization": f"Bearer {created['access_token']}"}

    resp = client.post(
        f"/api/visitor-sessions/{sid}/agent-chat",
        headers=headers,
        json={"message": "chnowa les formations fi IIT-AGT ?", "language_hint": "arabizi"},
    )
    assert resp.status_code == 200
    assert resp.json()["grounded"] is True
    assert resp.json()["messages_remaining"] == created["message_limit"] - 1

    msgs = client.get(f"/api/visitor-sessions/{sid}/messages", headers=headers).json()
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user"
    assert msgs[1]["role"] == "assistant"


def test_tool_discovery_filters_by_role(make_agent_client, db_session) -> None:
    client, _ = make_agent_client([])

    # Visitor sees only public read-only catalog tools
    visitor_tools = {t["name"] for t in client.get("/api/v1/agent/tools").json()}
    assert "search_formations" in visitor_tools
    assert "get_formation_tuition_fees" in visitor_tools
    assert "get_formation_admission_conditions" in visitor_tools
    assert "create_preregistration_draft" not in visitor_tools
    assert "list_candidates_overview" not in visitor_tools

    # Candidate sees catalog + candidate tools, not staff tools
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "tools.cand@example.com",
            "full_name": "Tools Candidate",
            "password": "PasswordTools123!",
        },
    ).json()
    cand_tools = {
        t["name"]
        for t in client.get(
            "/api/v1/agent/tools",
            headers={"Authorization": f"Bearer {reg['access_token']}"},
        ).json()
    }
    assert "create_preregistration_draft" in cand_tools
    assert "update_candidate_profile" in cand_tools
    assert "list_candidates_overview" not in cand_tools

    # Responsable with permission sees staff tools, not candidate mutating tools
    role = db_session.scalar(select(Role).where(Role.code == "responsable"))
    inst = Institution(code="IIT-TOOLS", name="IIT Tools")
    db_session.add(inst)
    db_session.flush()
    staff = AppUser(
        email="tools.staff@example.com",
        full_name="Staff Tools",
        password_hash=hash_password("StaffToolsPass123!"),
        role_id=role.id,
        institution_id=inst.id,
        is_active=True,
    )
    db_session.add(staff)
    db_session.flush()
    db_session.add(
        StaffPermission(user_id=staff.id, permission="academique", institution_id=inst.id)
    )
    db_session.flush()
    staff_token = client.post(
        "/api/v1/auth/login",
        json={"email": "tools.staff@example.com", "password": "StaffToolsPass123!"},
    ).json()["access_token"]
    staff_tools = {
        t["name"]
        for t in client.get(
            "/api/v1/agent/tools",
            headers={"Authorization": f"Bearer {staff_token}"},
        ).json()
    }
    assert "list_candidates_overview" in staff_tools
    assert "create_preregistration_draft" not in staff_tools
