"""SA-78 (question bank and criteria) and SA-79 (interactive interview)."""

from __future__ import annotations

from app.models.applications import CandidateProfile
from seed.load_interview_bank import load as load_bank
from tests.requests.helpers import login, make_candidate, make_staff, seed_world

LONG = ("Je souhaite rejoindre cette formation car elle correspond exactement a mon projet "
        "professionnel et a ce que j'aime apprendre depuis le lycee avec beaucoup de motivation.")

QUESTION = {
    "institution_code": "IIT-R", "category": "connaissances", "formation_kind": "licence",
    "prompt": "Qu'est-ce qu'une base de données relationnelle ?", "tags": ["Informatique", " donnees ", "informatique"],
    "criteria": [{"label": "Définition", "weight": "2.0", "indicators": ["tables", "relations"]}],
}


def _submitted_prereg(client, headers, formation_id) -> int:
    pid = client.post("/api/v1/preregistrations", headers=headers, json={"formation_id": formation_id}).json()["id"]
    client.post(f"/api/v1/preregistrations/{pid}/submit", headers=headers, json={"consent": True})
    return pid


# --- SA-78 -----------------------------------------------------------------------------


def test_staff_manage_the_bank_within_their_institution(client, db_session):
    w = seed_world(db_session)
    make_staff(db_session, "ent.iit@example.com", w.iit, ["entretien"])
    make_staff(db_session, "ent.isb@example.com", w.isb, ["entretien"])
    make_staff(db_session, "admin@example.com", w.iit, ["administration"])
    make_candidate(db_session, "c@example.com")
    iit, isb, admin, cand = (login(client, e) for e in
                             ("ent.iit@example.com", "ent.isb@example.com", "admin@example.com", "c@example.com"))

    created = client.post("/api/v1/interview-questions", headers=iit, json=QUESTION)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["tags"] == ["informatique", "donnees"]  # normalised, deduplicated
    assert body["criteria"][0]["indicators"] == ["tables", "relations"]
    qid = body["id"]

    assert client.patch(f"/api/v1/interview-questions/{qid}", headers=isb, json={"is_active": False}).status_code == 403
    assert client.get("/api/v1/interview-questions", headers=cand).status_code == 403
    shared = {**QUESTION, "institution_code": None}
    assert client.post("/api/v1/interview-questions", headers=iit, json=shared).status_code == 403
    assert client.post("/api/v1/interview-questions", headers=admin, json=shared).status_code == 201
    assert client.post("/api/v1/interview-questions", headers=iit, json={**QUESTION, "criteria": []}).status_code == 422

    patched = client.patch(f"/api/v1/interview-questions/{qid}", headers=iit, json={
        "is_active": False, "criteria": [{"label": "Exemple", "indicators": ["Exemple concret"]}]}).json()
    assert patched["is_active"] is False
    assert [c["label"] for c in patched["criteria"]] == ["Exemple"]
    assert client.patch(f"/api/v1/interview-questions/{qid}", headers=iit, json={"prompt": None}).status_code == 422

    listed = client.get("/api/v1/interview-questions", headers=iit, params={"active": "false"}).json()
    assert [q["id"] for q in listed] == [qid]


def test_demo_bank_loader_is_idempotent(db_session):
    first = load_bank(db_session)
    second = load_bank(db_session)
    assert first == {"created": 9, "updated": 0}
    assert second == {"created": 0, "updated": 9}


# --- SA-79 -----------------------------------------------------------------------------


def test_interview_is_personalised_adaptive_and_reaches_the_end(client, db_session):
    w = seed_world(db_session)
    load_bank(db_session)
    user = make_candidate(db_session, "int@example.com")
    db_session.add(CandidateProfile(user_id=user.id, favorite_subjects=["Informatique"], interests=["programmation"]))
    db_session.flush()
    cand = login(client, "int@example.com")

    draft = client.post("/api/v1/preregistrations", headers=cand, json={"formation_id": w.licence.id}).json()["id"]
    assert client.post(f"/api/v1/preregistrations/{draft}/interview-sessions", headers=cand).status_code == 409
    client.post(f"/api/v1/preregistrations/{draft}/submit", headers=cand, json={"consent": True})

    started = client.post(f"/api/v1/preregistrations/{draft}/interview-sessions", headers=cand)
    assert started.status_code == 201, started.text
    session = started.json()
    assert [p["category"] for p in session["plan"]] == [
        "motivation", "projet", "connaissances", "raisonnement", "communication"]
    knowledge = next(p for p in session["plan"] if p["category"] == "connaissances")
    assert knowledge["matched_tags"] == ["informatique", "programmation"]  # profile-driven choice
    assert session["current"]["number"] == 1 and session["current"]["is_follow_up"] is False
    sid = session["id"]
    url = f"/api/v1/interview-sessions/{sid}/answers"
    assert client.post(f"/api/v1/preregistrations/{draft}/interview-sessions", headers=cand).status_code == 409

    short = client.post(url, headers=cand, json={"answer": "Parce que j'aime ça."}).json()
    assert short["current"]["is_follow_up"] is True and short["current"]["number"] == 1
    after_follow_up = client.post(url, headers=cand, json={"answer": "Un projet de site web au lycée."}).json()
    assert after_follow_up["current"]["number"] == 2 and after_follow_up["current"]["is_follow_up"] is False

    for _ in range(4):
        last = client.post(url, headers=cand, json={"answer": LONG})
    done = last.json()
    assert done["status"] == "TERMINE" and done["completed_at"] and done["current"] is None
    assert done["answered"] == 5 and len(done["transcript"]) == 6
    assert [t["is_follow_up"] for t in done["transcript"]][:2] == [False, True]
    assert client.post(url, headers=cand, json={"answer": LONG}).status_code == 409


def test_interview_access_abandon_and_empty_bank(client, db_session):
    w = seed_world(db_session)
    make_candidate(db_session, "a@example.com")
    make_candidate(db_session, "b@example.com")
    make_staff(db_session, "ent.iit@example.com", w.iit, ["entretien"])
    make_staff(db_session, "ent.isb@example.com", w.isb, ["entretien"])
    a, b, iit, isb = (login(client, e) for e in
                      ("a@example.com", "b@example.com", "ent.iit@example.com", "ent.isb@example.com"))
    pid = _submitted_prereg(client, a, w.licence.id)

    # No question in the bank yet: the interview cannot start.
    assert client.post(f"/api/v1/preregistrations/{pid}/interview-sessions", headers=a).status_code == 409

    load_bank(db_session)
    sid = client.post(f"/api/v1/preregistrations/{pid}/interview-sessions", headers=a).json()["id"]
    assert client.get(f"/api/v1/interview-sessions/{sid}", headers=b).status_code == 404
    assert client.post(f"/api/v1/interview-sessions/{sid}/answers", headers=b, json={"answer": LONG}).status_code == 404
    assert client.post(f"/api/v1/interview-sessions/{sid}/answers", headers=a, json={"answer": "   "}).status_code == 422
    assert client.get(f"/api/v1/preregistrations/{pid}/interview-sessions", headers=iit).json()[0]["id"] == sid
    assert client.get(f"/api/v1/preregistrations/{pid}/interview-sessions", headers=isb).status_code == 404

    abandoned = client.post(f"/api/v1/interview-sessions/{sid}/abandon", headers=a).json()
    assert abandoned["status"] == "ABANDONNE"
    # A new attempt is possible once the previous one is closed.
    assert client.post(f"/api/v1/preregistrations/{pid}/interview-sessions", headers=a).status_code == 201
