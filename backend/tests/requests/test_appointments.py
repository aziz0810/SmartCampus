"""SA-75: appointment slots, booking, proposals and follow-up."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.requests.helpers import login, make_candidate, make_staff, seed_world


def _when(days: int, hours: int = 0) -> tuple[str, str]:
    start = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=days, hours=hours)
    return start.isoformat(), (start + timedelta(minutes=30)).isoformat()


def _slot(client, headers, days: int, hours: int = 0, institution: str = "IIT-R"):
    starts, ends = _when(days, hours)
    return client.post("/api/v1/slots", headers=headers,
                       json={"institution_code": institution, "starts_at": starts, "ends_at": ends})


def test_slots_are_opened_by_interview_staff_of_the_institution(client, db_session):
    w = seed_world(db_session)
    make_staff(db_session, "ent@example.com", w.iit, ["entretien"])
    make_staff(db_session, "aca@example.com", w.iit, ["academique"])
    ent, aca = login(client, "ent@example.com"), login(client, "aca@example.com")

    created = _slot(client, ent, 3)
    assert created.status_code == 201, created.text
    assert created.json()["available"] is True
    assert _slot(client, ent, 3).status_code == 409                     # same start, same staff
    assert _slot(client, ent, -1).status_code == 422                    # in the past
    assert _slot(client, aca, 4).status_code == 403                     # no interview permission
    assert _slot(client, ent, 4, institution="ISB-R").status_code == 403  # other institution
    starts, _ = _when(5)
    assert client.post("/api/v1/slots", headers=ent, json={
        "institution_code": "IIT-R", "starts_at": starts, "ends_at": starts}).status_code == 422


def test_candidate_books_a_free_slot_and_others_cannot_take_it(client, db_session):
    w = seed_world(db_session)
    make_staff(db_session, "ent@example.com", w.iit, ["entretien"])
    make_candidate(db_session, "x@example.com")
    make_candidate(db_session, "y@example.com")
    ent, x, y = login(client, "ent@example.com"), login(client, "x@example.com"), login(client, "y@example.com")
    slot_id = _slot(client, ent, 2).json()["id"]

    assert client.get("/api/v1/slots", headers=x).json()["total"] == 1
    booked = client.post("/api/v1/appointments", headers=x, json={"slot_id": slot_id})
    assert booked.status_code == 201, booked.text
    assert booked.json()["status"] == "CONFIRME" and booked.json()["confirmed_at"]

    assert client.post("/api/v1/appointments", headers=y, json={"slot_id": slot_id}).status_code == 409
    assert client.get("/api/v1/slots", headers=y).json()["total"] == 0
    staff_view = client.get("/api/v1/slots", headers=ent).json()["items"]
    assert staff_view[0]["available"] is False

    appointment_id = booked.json()["id"]
    assert client.get(f"/api/v1/appointments/{appointment_id}", headers=y).status_code == 404
    assert client.get("/api/v1/appointments", headers=x).json()["total"] == 1

    # Cancelling frees the slot again.
    cancelled = client.patch(f"/api/v1/appointments/{appointment_id}", headers=x,
                             json={"action": "cancel", "reason": "Empêchement"})
    assert cancelled.json()["status"] == "ANNULE" and cancelled.json()["cancel_reason"] == "Empêchement"
    assert client.post("/api/v1/appointments", headers=y, json={"slot_id": slot_id}).status_code == 201


def test_staff_proposes_candidate_confirms_staff_records_the_outcome(client, db_session):
    w = seed_world(db_session)
    ent_user = make_staff(db_session, "ent@example.com", w.iit, ["entretien"])
    cand_user = make_candidate(db_session, "z@example.com")
    ent, cand = login(client, "ent@example.com"), login(client, "z@example.com")
    slot_id = _slot(client, ent, 6).json()["id"]

    assert client.post("/api/v1/appointments", headers=ent, json={"slot_id": slot_id}).status_code == 422
    proposed = client.post("/api/v1/appointments", headers=ent,
                           json={"slot_id": slot_id, "candidate_id": cand_user.id})
    assert proposed.status_code == 201 and proposed.json()["status"] == "PROPOSE"
    aid = proposed.json()["id"]
    url = f"/api/v1/appointments/{aid}"

    assert client.patch(url, headers=ent, json={"action": "confirm"}).status_code == 403
    assert client.patch(url, headers=ent, json={"action": "done"}).status_code == 409  # not confirmed yet
    assert client.patch(url, headers=cand, json={"action": "confirm"}).json()["status"] == "CONFIRME"
    assert client.patch(url, headers=cand, json={"action": "done"}).status_code == 403
    done = client.patch(url, headers=ent, json={"action": "done"})
    assert done.json()["status"] == "REALISE"
    assert [h["to_status"] for h in done.json()["history"]] == ["PROPOSE", "CONFIRME", "REALISE"]
    assert done.json()["history"][-1]["actor_id"] == ent_user.id
    assert client.patch(url, headers=cand, json={"action": "cancel"}).status_code == 409


def test_booking_can_be_linked_to_a_submitted_preregistration(client, db_session):
    w = seed_world(db_session)
    make_staff(db_session, "ent@example.com", w.iit, ["entretien"])
    make_candidate(db_session, "p@example.com")
    ent, cand = login(client, "ent@example.com"), login(client, "p@example.com")
    slot_id = _slot(client, ent, 7).json()["id"]

    pid = client.post("/api/v1/preregistrations", headers=cand, json={"formation_id": w.licence.id}).json()["id"]
    draft = client.post("/api/v1/appointments", headers=cand, json={"slot_id": slot_id, "preregistration_id": pid})
    assert draft.status_code == 409  # a draft cannot get an appointment

    client.post(f"/api/v1/preregistrations/{pid}/submit", headers=cand, json={"consent": True})
    linked = client.post("/api/v1/appointments", headers=cand, json={"slot_id": slot_id, "preregistration_id": pid})
    assert linked.status_code == 201 and linked.json()["preregistration_id"] == pid
