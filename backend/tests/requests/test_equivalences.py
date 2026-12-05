"""SA-70 (file), SA-71 (subject comparison), SA-72 (report and human decision)."""

from __future__ import annotations

from decimal import Decimal

from app.services.equivalences import normalize, similarity
from tests.requests.helpers import login, make_candidate, make_staff, seed_world

BASE = "/api/v1/equivalences"

COURSES = [
    # Matches "Algorithmique et structures de données" (6 cr): validated.
    {"name": "Algorithmique & structures de donnees", "credits": "6.0", "grade": "14.50"},
    # Matches "Analyse mathématique 1" but the grade is too low: partial.
    {"name": "Analyse Mathematique I", "credits": "4.0", "grade": "8.00"},
    # Matches "Bases de données relationnelles" but too few credits: partial.
    {"name": "Bases de données", "credits": "2.0", "grade": "15.00"},
    # Unrelated course: "Réseaux informatiques" stays uncovered.
    {"name": "Histoire de l'art", "credits": "3.0", "grade": "17.00"},
]


def _file(client, headers, w, **extra):
    body = {"target_formation_id": w.licence.id, "target_entry_year": 3,
            "previous_institution": "Faculté test", "courses": COURSES, **extra}
    response = client.post(BASE, headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def test_similarity_ignores_accents_case_and_small_words():
    assert normalize("Bases de Données") == ["bases", "donnees"]
    assert similarity("Algorithmique et structures de données", "algorithmique & structures de donnees") == 1.0
    assert similarity("Analyse mathématique 1", "Analyse Mathematique I") >= 0.6
    assert similarity("Réseaux informatiques", "Histoire de l'art") < 0.6


def test_candidate_builds_and_submits_a_file(client, db_session):
    w = seed_world(db_session)
    make_candidate(db_session, "eq1@example.com")
    cand = login(client, "eq1@example.com")

    created = _file(client, cand, w)
    assert created["status"] == "BROUILLON" and len(created["courses"]) == 4
    rid = created["id"]
    assert client.post(BASE, headers=cand, json={"target_formation_id": w.licence.id,
                                                 "target_entry_year": 3}).status_code == 409

    empty = client.post(BASE, headers=cand, json={"target_formation_id": w.ingenieur.id, "target_entry_year": 2})
    assert client.post(f"{BASE}/{empty.json()['id']}/submit", headers=cand, json={"consent": True}).status_code == 422

    replaced = client.put(f"{BASE}/{rid}/courses", headers=cand, json={"courses": COURSES[:2]})
    assert len(replaced.json()["courses"]) == 2
    bad = client.put(f"{BASE}/{rid}/courses", headers=cand, json={"courses": [{"name": "X", "grade": "21"}]})
    assert bad.status_code == 422

    submitted = client.post(f"{BASE}/{rid}/submit", headers=cand, json={"consent": True}).json()
    assert submitted["status"] == "SOUMISE" and submitted["consent_at"]
    assert client.put(f"{BASE}/{rid}/courses", headers=cand, json={"courses": COURSES}).status_code == 409


def test_analysis_compares_subjects_and_only_suggests_a_decision(client, db_session):
    w = seed_world(db_session)
    make_candidate(db_session, "eq2@example.com")
    cand = login(client, "eq2@example.com")
    rid = _file(client, cand, w)["id"]

    # The candidate can get a pre-analysis of their own draft.
    response = client.post(f"{BASE}/{rid}/analysis", headers=cand, json={"program_id": w.program.id})
    assert response.status_code == 200, response.text
    analysis = response.json()

    by_code = {d["subject_code"]: d for d in analysis["details"]}
    # Semesters 1-4 only, optional subjects excluded.
    assert set(by_code) == {"ALGO-R", "MATH-R", "BDD-R", "RES-R"}
    assert by_code["ALGO-R"]["status"] == "valide"
    assert by_code["MATH-R"]["status"] == "partiel"
    assert any("Note" in r for r in by_code["MATH-R"]["reasons"])
    assert by_code["BDD-R"]["status"] == "partiel"
    assert any("Crédits" in r for r in by_code["BDD-R"]["reasons"])
    assert by_code["RES-R"]["status"] == "non_couvert"

    assert Decimal(analysis["required_credits"]) == Decimal("20.0")
    assert Decimal(analysis["validated_credits"]) == Decimal("6.0")
    assert Decimal(analysis["coverage"]) == Decimal("0.300")
    assert analysis["suggested_decision"] == "REFUSEE"
    assert analysis["human_decision_required"] is True
    assert "n'est pas une décision" in analysis["summary"]
    assert client.get(f"{BASE}/{rid}/analysis", headers=cand).json()["coverage"] == analysis["coverage"]

    wrong_program = client.post(f"{BASE}/{rid}/analysis", headers=cand, json={"program_id": w.other_program.id})
    assert wrong_program.status_code == 422


def test_entry_in_first_year_has_nothing_to_compare(client, db_session):
    w = seed_world(db_session)
    make_candidate(db_session, "eq3@example.com")
    cand = login(client, "eq3@example.com")
    rid = _file(client, cand, w, target_entry_year=1)["id"]
    assert client.post(f"{BASE}/{rid}/analysis", headers=cand, json={"program_id": w.program.id}).status_code == 422


def test_staff_review_cycle_ends_with_a_reasoned_human_decision(client, db_session):
    w = seed_world(db_session)
    make_candidate(db_session, "eq4@example.com")
    make_staff(db_session, "aca@example.com", w.iit, ["academique"])
    make_staff(db_session, "other@example.com", w.isb, ["academique"])
    cand, staff, other = login(client, "eq4@example.com"), login(client, "aca@example.com"), login(client, "other@example.com")

    rid = _file(client, cand, w)["id"]
    client.post(f"{BASE}/{rid}/submit", headers=cand, json={"consent": True})
    url = f"{BASE}/{rid}/transitions"

    assert client.post(url, headers=other, json={"to_status": "EN_VERIFICATION"}).status_code == 403
    assert client.post(f"{BASE}/{rid}/analysis", headers=other, json={"program_id": w.program.id}).status_code == 403
    assert client.post(url, headers=staff, json={"to_status": "EN_VERIFICATION"}).status_code == 200
    assert client.post(url, headers=staff, json={"to_status": "INCOMPLETE"}).status_code == 422  # say what is missing
    assert client.post(url, headers=staff, json={"to_status": "INCOMPLETE",
                                                 "reason": "Relevé de notes manquant"}).status_code == 200

    # The candidate completes the file and resubmits it.
    client.put(f"{BASE}/{rid}/courses", headers=cand, json={"courses": COURSES})
    resubmitted = client.post(f"{BASE}/{rid}/submit", headers=cand, json={"consent": True}).json()
    assert resubmitted["status"] == "EN_VERIFICATION"

    client.post(url, headers=staff, json={"to_status": "EN_EVALUATION"})
    assert client.post(url, headers=staff, json={"to_status": "PARTIELLE",
                                                 "reason": "Voir analyse"}).status_code == 409  # no analysis yet
    client.post(f"{BASE}/{rid}/analysis", headers=staff, json={"program_id": w.program.id})
    assert client.post(url, headers=staff, json={"to_status": "PARTIELLE"}).status_code == 422  # reason required

    decided = client.post(url, headers=staff, json={"to_status": "PARTIELLE",
                                                    "reason": "Algorithmique validée, le reste à suivre"})
    assert decided.status_code == 200
    data = decided.json()
    # The responsable may differ from the suggestion (REFUSEE): the human decides.
    assert data["status"] == "PARTIELLE" and data["decided_by_id"] and data["decided_at"]
    assert [h["to_status"] for h in data["history"]] == [
        "BROUILLON", "SOUMISE", "EN_VERIFICATION", "INCOMPLETE", "EN_VERIFICATION", "EN_EVALUATION", "PARTIELLE",
    ]
    assert client.post(f"{BASE}/{rid}/analysis", headers=staff, json={"program_id": w.program.id}).status_code == 409
    assert client.get(f"{BASE}/{rid}", headers=other).status_code == 404
