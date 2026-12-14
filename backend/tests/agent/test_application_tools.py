"""SA-76: the agent accompanies pre-registration, appointments and equivalences."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from app.agent.application_tools import BookArgs, PreanalysisArgs
from app.agent.orchestrator import default_registry
from app.agent.registry import AgentActorContext
from tests.requests.helpers import login, make_candidate, make_staff, seed_world


def _plan(tool: str, arguments: dict) -> str:
    return json.dumps({"detected_language": "fr", "intent": "demarches",
                       "tool_calls": [{"tool": tool, "arguments": arguments}]})


def _slot(client, headers, days: int = 3) -> int:
    start = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=days)
    response = client.post("/api/v1/slots", headers=headers, json={
        "institution_code": "IIT-R", "starts_at": start.isoformat(),
        "ends_at": (start + timedelta(minutes=30)).isoformat()})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _confirm(client, headers, chat_body) -> dict:
    assert chat_body["tool_calls"][0]["status"] == "confirmation_required", chat_body
    action_id = chat_body["pending_confirmations"][0]["action_id"]
    response = client.post(f"/api/v1/agent/confirmations/{action_id}", headers=headers, json={"approved": True})
    assert response.status_code == 200, response.text
    return response.json()


def test_new_tools_are_registered_for_candidates_only():
    names = {"get_my_applications", "list_available_slots", "run_equivalence_preanalysis", "book_appointment",
             "confirm_proposed_appointment", "cancel_appointment", "submit_preregistration",
             "withdraw_preregistration", "submit_equivalence_request"}
    specs = {s.name: s for s in default_registry.all_tools() if s.name in names}
    assert set(specs) == names
    assert all(s.allowed_actors == frozenset({"candidat"}) for s in specs.values())
    mutating = {n for n, s in specs.items() if s.mutating}
    assert mutating == {"book_appointment", "confirm_proposed_appointment", "cancel_appointment",
                        "submit_preregistration", "withdraw_preregistration", "submit_equivalence_request"}


def test_submission_through_the_agent_waits_for_explicit_consent(make_agent_client, db_session):
    w = seed_world(db_session)
    make_candidate(db_session, "agent.sub@example.com")
    client, _ = make_agent_client([])
    cand = login(client, "agent.sub@example.com")
    pid = client.post("/api/v1/preregistrations", headers=cand, json={"formation_id": w.licence.id}).json()["id"]

    plan = _plan("submit_preregistration", {"preregistration_id": pid})
    client, _ = make_agent_client([plan, "Confirmez-vous la soumission ?"])
    chat = client.post("/api/v1/agent/chat", headers=cand, json={"message": "Soumets ma préinscription"}).json()
    summary = chat["pending_confirmations"][0]["summary"]
    assert "consentez" in summary
    # Nothing happens before the candidate approves.
    assert client.get(f"/api/v1/preregistrations/{pid}", headers=cand).json()["status"] == "BROUILLON"

    result = _confirm(client, cand, chat)["result"]
    assert result["ok"] is True and result["preregistration"]["status"] == "SOUMISE"
    stored = client.get(f"/api/v1/preregistrations/{pid}", headers=cand).json()
    assert stored["status"] == "SOUMISE" and stored["consent_at"]


def test_agent_lists_slots_and_books_one_after_confirmation(make_agent_client, db_session):
    w = seed_world(db_session)
    make_staff(db_session, "ent.agent@example.com", w.iit, ["entretien"])
    make_candidate(db_session, "agent.book@example.com")
    make_candidate(db_session, "agent.other@example.com")
    client, _ = make_agent_client([])
    ent, cand, other = (login(client, e) for e in
                        ("ent.agent@example.com", "agent.book@example.com", "agent.other@example.com"))
    slot_id = _slot(client, ent)

    client, provider = make_agent_client([
        _plan("list_available_slots", {"institution": "IIT-R"}), "Voici les créneaux libres.",
        _plan("book_appointment", {"slot_id": slot_id}), "Confirmez-vous la réservation ?",
        _plan("book_appointment", {"slot_id": slot_id}), "Confirmez-vous la réservation ?",
    ])
    listed = client.post("/api/v1/agent/chat", headers=cand, json={"message": "Quels créneaux ?"}).json()
    assert listed["tool_calls"][0]["status"] == "ok"
    assert f'"slot_id": {slot_id}' in json.dumps(provider.calls[1], ensure_ascii=False).replace('\\"', '"')

    booked = client.post("/api/v1/agent/chat", headers=cand, json={"message": "Réserve-le"}).json()
    result = _confirm(client, cand, booked)["result"]
    assert result["ok"] is True and result["appointment"]["status"] == "CONFIRME"

    # Another candidate is told the slot is taken instead of crashing.
    second = client.post("/api/v1/agent/chat", headers=other, json={"message": "Je veux ce créneau"}).json()
    refused = _confirm(client, other, second)["result"]
    assert refused["ok"] is False and "déjà pris" in refused["error"]


def test_preanalysis_tool_stays_within_the_candidates_own_files(make_agent_client, db_session):
    w = seed_world(db_session)
    owner = make_candidate(db_session, "eq.owner@example.com")
    intruder = make_candidate(db_session, "eq.intruder@example.com")
    client, _ = make_agent_client([])
    cand = login(client, "eq.owner@example.com")
    rid = client.post("/api/v1/equivalences", headers=cand, json={
        "target_formation_id": w.licence.id, "target_entry_year": 3,
        "courses": [{"name": "Algorithmique et structures de données", "credits": "6.0", "grade": "14"}],
    }).json()["id"]

    tool = default_registry.get("run_equivalence_preanalysis")
    mine = tool.handler(db_session, AgentActorContext.from_user(db_session, owner, actor_key="t"),
                        PreanalysisArgs(request_id=rid))
    assert mine["ok"] is True and mine["human_decision_required"] is True
    assert mine["suggested_decision"] in {"ACCEPTEE", "PARTIELLE", "REFUSEE"}

    stolen = tool.handler(db_session, AgentActorContext.from_user(db_session, intruder, actor_key="t"),
                          PreanalysisArgs(request_id=rid))
    assert stolen == {"ok": False, "error": "Élément introuvable parmi vos dossiers."}


def test_visitor_cannot_book_through_the_agent(make_agent_client, db_session):
    w = seed_world(db_session)
    make_staff(db_session, "ent.v@example.com", w.iit, ["entretien"])
    client, _ = make_agent_client([])
    slot_id = _slot(client, login(client, "ent.v@example.com"))
    client, _ = make_agent_client([_plan("book_appointment", {"slot_id": slot_id}), "Je ne peux pas."])
    body = client.post("/api/v1/agent/chat", json={"message": "Réserve ce créneau"}).json()
    assert body["tool_calls"][0]["status"] == "denied"
    assert body["pending_confirmations"] == []
    assert BookArgs(slot_id=slot_id).slot_id == slot_id


def test_confirmation_recap_is_readable_and_never_leaks_other_files(make_agent_client, db_session):
    w = seed_world(db_session)
    make_staff(db_session, "ent.recap@example.com", w.iit, ["entretien"])
    make_candidate(db_session, "recap.me@example.com")
    make_candidate(db_session, "recap.other@example.com")
    client, _ = make_agent_client([])
    ent, me, other = (login(client, e) for e in
                      ("ent.recap@example.com", "recap.me@example.com", "recap.other@example.com"))
    slot_id = _slot(client, ent, days=4)
    my_prereg = client.post("/api/v1/preregistrations", headers=me, json={"formation_id": w.licence.id}).json()["id"]
    client.post(f"/api/v1/preregistrations/{my_prereg}/submit", headers=me, json={"consent": True})

    book = _plan("book_appointment", {"slot_id": slot_id, "preregistration_id": my_prereg})
    client, provider = make_agent_client([book, "Récapitulatif.", book, "Récapitulatif."])
    mine = client.post("/api/v1/agent/chat", headers=me, json={"message": "Réserve"}).json()
    recap = mine["pending_confirmations"][0]["summary"]
    assert "heure de Tunis" in recap and "IIT-R" in recap and "Licence Info" in recap
    # The planner is told to collect missing information step by step.
    assert "collect information step by step" in provider.calls[0][0]["content"]

    # Someone else naming my pre-registration gets a recap without my formation.
    theirs = client.post("/api/v1/agent/chat", headers=other, json={"message": "Réserve"}).json()
    assert "Licence Info" not in theirs["pending_confirmations"][0]["summary"]


def test_submit_recap_names_the_formation_and_falls_back_when_unknown(make_agent_client, db_session):
    w = seed_world(db_session)
    make_candidate(db_session, "recap.sub@example.com")
    client, _ = make_agent_client([])
    cand = login(client, "recap.sub@example.com")
    pid = client.post("/api/v1/preregistrations", headers=cand,
                      json={"formation_id": w.licence.id, "academic_year": "2026-2027"}).json()["id"]

    client, _ = make_agent_client([
        _plan("submit_preregistration", {"preregistration_id": pid}), "Récapitulatif.",
        _plan("submit_preregistration", {"preregistration_id": 999999}), "Récapitulatif.",
    ])
    known = client.post("/api/v1/agent/chat", headers=cand, json={"message": "Soumets"}).json()
    summary = known["pending_confirmations"][0]["summary"]
    assert "Licence Info" in summary and "2026-2027" in summary and "consentez" in summary
    unknown = client.post("/api/v1/agent/chat", headers=cand, json={"message": "Soumets"}).json()
    assert unknown["pending_confirmations"][0]["summary"].startswith("Soumettre la préinscription n°999999")
