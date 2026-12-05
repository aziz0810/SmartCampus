"""SA-74: pre-registration service."""

from __future__ import annotations

from tests.requests.helpers import login, make_candidate, make_staff, seed_world

BASE = "/api/v1/preregistrations"


def test_candidate_creates_submits_and_withdraws_a_preregistration(client, db_session):
    w = seed_world(db_session)
    make_candidate(db_session, "amina@example.com")
    amina = login(client, "amina@example.com")

    created = client.post(BASE, headers=amina, json={"formation_id": w.licence.id,
                                                     "specialty_id": w.gl.id,
                                                     "academic_year": "2026-2027"})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "BROUILLON" and body["institution_code"] == "IIT-R"
    pid = body["id"]

    duplicate = client.post(BASE, headers=amina, json={"formation_id": w.licence.id})
    assert duplicate.status_code == 409

    assert client.post(f"{BASE}/{pid}/submit", headers=amina, json={"consent": False}).status_code == 422
    submitted = client.post(f"{BASE}/{pid}/submit", headers=amina, json={"consent": True})
    assert submitted.status_code == 200
    data = submitted.json()
    assert data["status"] == "SOUMISE" and data["consent_at"] and data["submitted_at"]
    assert [h["to_status"] for h in data["history"]] == ["BROUILLON", "SOUMISE"]
    assert client.post(f"{BASE}/{pid}/submit", headers=amina, json={"consent": True}).status_code == 409

    withdrawn = client.post(f"{BASE}/{pid}/withdraw", headers=amina, params={"reason": "Autre choix"})
    assert withdrawn.json()["status"] == "ABANDONNEE"
    assert client.post(f"{BASE}/{pid}/withdraw", headers=amina).status_code == 409

    # The closed file no longer blocks a new one for the same formation.
    assert client.post(BASE, headers=amina, json={"formation_id": w.licence.id}).status_code == 201


def test_validation_and_isolation_between_candidates(client, db_session):
    w = seed_world(db_session)
    make_candidate(db_session, "a@example.com")
    make_candidate(db_session, "b@example.com")
    a, b = login(client, "a@example.com"), login(client, "b@example.com")

    wrong_specialty = client.post(BASE, headers=a, json={"formation_id": w.ingenieur.id, "specialty_id": w.gl.id})
    assert wrong_specialty.status_code == 422
    assert client.post(BASE, headers=a, json={"formation_id": 999999}).status_code == 404
    assert client.post(BASE, headers=a, json={"formation_id": w.licence.id, "academic_year": "2026"}).status_code == 422

    pid = client.post(BASE, headers=a, json={"formation_id": w.licence.id}).json()["id"]
    assert client.get(f"{BASE}/{pid}", headers=b).status_code == 404
    assert client.post(f"{BASE}/{pid}/submit", headers=b, json={"consent": True}).status_code == 404
    assert client.get(BASE, headers=b).json()["total"] == 0
    assert client.get(BASE, headers=a).json()["total"] == 1
    assert client.get(BASE).status_code == 401
    assert client.get(BASE, headers=a, params={"status": "INCONNU"}).status_code == 422


def test_staff_moves_the_file_within_their_institution(client, db_session):
    w = seed_world(db_session)
    make_candidate(db_session, "c@example.com")
    make_staff(db_session, "aca.iit@example.com", w.iit, ["academique"])
    make_staff(db_session, "aca.isb@example.com", w.isb, ["academique"])
    cand, iit, isb = login(client, "c@example.com"), login(client, "aca.iit@example.com"), login(client, "aca.isb@example.com")

    pid = client.post(BASE, headers=cand, json={"formation_id": w.licence.id}).json()["id"]
    url = f"{BASE}/{pid}/transitions"
    assert client.post(url, headers=iit, json={"to_status": "ENTRETIEN"}).status_code == 409  # still a draft
    client.post(f"{BASE}/{pid}/submit", headers=cand, json={"consent": True})

    assert client.post(url, headers=cand, json={"to_status": "ENTRETIEN"}).status_code == 403
    assert client.post(url, headers=isb, json={"to_status": "ENTRETIEN"}).status_code == 403
    assert client.get(f"{BASE}/{pid}", headers=isb).status_code == 404
    assert client.get(BASE, headers=isb).json()["total"] == 0
    assert client.get(BASE, headers=iit, params={"status": "SOUMISE"}).json()["total"] == 1

    assert client.post(url, headers=iit, json={"to_status": "ENTRETIEN"}).status_code == 200
    assert client.post(url, headers=iit, json={"to_status": "INSCRITE"}).status_code == 409
    assert client.post(url, headers=iit, json={"to_status": "REFUSEE"}).status_code == 422  # reason required
    admitted = client.post(url, headers=iit, json={"to_status": "ADMISE", "reason": "Entretien concluant"})
    assert admitted.status_code == 200
    data = admitted.json()
    assert data["status"] == "ADMISE" and data["decided_at"] and data["decision_reason"] == "Entretien concluant"
    assert data["history"][-1]["reason"] == "Entretien concluant"
    assert client.post(url, headers=iit, json={"to_status": "INSCRITE"}).json()["status"] == "INSCRITE"
    assert client.post(f"{BASE}/{pid}/withdraw", headers=cand).status_code == 409
