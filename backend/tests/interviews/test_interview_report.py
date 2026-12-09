"""SA-80: interview answers compared to the criteria, report with level, strengths and difficulties."""

from __future__ import annotations

from app.models.applications import CandidateProfile
from app.services.interview_report import _stem, _tokens, indicator_found, unreliable_reason
from seed.load_interview_bank import load as load_bank
from tests.requests.helpers import login, make_candidate, make_staff, seed_world

ANSWERS = {
    # all indicators of "Motivation argumentée", 2 of 3 for "Connaissance de la formation"
    "motivation": (
        "Pour une raison personnelle : je programme depuis le lycée et cette formation correspond à ce que "
        "j'aime. Le contenu des cours et les débouchés dans le développement me motivent, par exemple mon "
        "projet concret de site web pour le club du lycée."
    ),
    # none of the expected elements
    "projet": (
        "Je ne sais pas encore exactement ce que je veux faire plus tard, je verrai bien après mes études ici "
        "en fonction de ce qui me plaira le plus."
    ),
    # all indicators of both criteria
    "connaissances": (
        "Un algorithme est une suite d'étapes ordonnées qui transforme une entrée en une sortie. Par exemple, "
        "une recette de cuisine est un exemple concret : chaque étape vient dans un ordre précis."
    ),
    # Arabizi: not evaluated, to be checked by a responsable
    "raisonnement": (
        "el parking yet3abba ba3d 8 heures ya3ni ykoun 3amer 3la 16 h, 7sebt kol se3a 15 karhba w barcha "
        "verification mta3 el calcul"
    ),
    # all indicators of both criteria
    "communication": (
        "Dans le contexte d'un projet de robotique au lycée, mon rôle était de coordonner l'équipe. Mon action "
        "a été d'organiser l'écoute de chacun et le résultat a été la résolution du conflit sur le planning."
    ),
}


def _start(client, db_session, email="report@example.com"):
    w = seed_world(db_session)
    load_bank(db_session)
    user = make_candidate(db_session, email)
    db_session.add(CandidateProfile(user_id=user.id, favorite_subjects=["Informatique"], interests=["programmation"]))
    db_session.flush()
    cand = login(client, email)
    pid = client.post("/api/v1/preregistrations", headers=cand, json={"formation_id": w.licence.id}).json()["id"]
    client.post(f"/api/v1/preregistrations/{pid}/submit", headers=cand, json={"consent": True})
    session = client.post(f"/api/v1/preregistrations/{pid}/interview-sessions", headers=cand).json()
    return w, cand, session


def _answer_all(client, cand, session):
    url = f"/api/v1/interview-sessions/{session['id']}/answers"
    current = session
    while current["status"] == "EN_COURS":
        category = current["current"]["category"]
        text = ANSWERS[category] if not current["current"]["is_follow_up"] else "Rien à ajouter de plus."
        current = client.post(url, headers=cand, json={"answer": text}).json()
    return current


# --- matching rules ---------------------------------------------------------------------


def _stems(text: str) -> set[str]:
    return {_stem(w) for w in _tokens(text)}


def test_indicators_ignore_accents_case_and_plural():
    assert indicator_found("debouches", _stems("Les DÉBOUCHÉS du métier"))
    assert indicator_found("exemple concret", _stems("des exemples concrets"))
    assert indicator_found("raison personnelle", _stems("une raison très personnelle"))
    assert not indicator_found("raison personnelle", _stems("je n'ai pas d'avis"))


def test_numbers_are_required_and_half_of_the_words_is_enough():
    assert indicator_found("16 h", _stems("il sera plein à 16 h"))
    assert not indicator_found("16 h", _stems("il sera plein à 17 h"))
    assert indicator_found("travail en equipe", _stems("le travail me plaît"))
    assert not indicator_found("", _stems("texte"))


def test_answers_that_cannot_be_evaluated_reliably():
    prompt = "Pourquoi souhaitez-vous rejoindre cette formation ?"
    assert unreliable_reason("", prompt) == "Pas de réponse."
    assert unreliable_reason("Parce que j'aime ça.", prompt) == "Réponse trop courte pour être évaluée."
    assert unreliable_reason("Je souhaite rejoindre cette formation pourquoi souhaitez rejoindre formation",
                             prompt) == "La réponse reprend surtout la question."
    assert unreliable_reason("oui " * 12, prompt) == "Réponse répétitive."
    assert unreliable_reason("أريد دراسة الإعلامية لأنني أحب البرمجة كثيرا منذ الصغر", prompt).startswith("Réponse en arabe")
    assert unreliable_reason("nheb na9ra informatique 5ater n7eb el programmation barcha", prompt).startswith(
        "Réponse en arabe ou en arabizi")
    # French ordinals are not Arabizi
    assert unreliable_reason("Je veux entrer en 2eme annee puis en 3eme annee avec une bonne moyenne.", prompt) is None


# --- report -----------------------------------------------------------------------------


def test_report_of_a_finished_interview(client, db_session):
    w, cand, session = _start(client, db_session)
    report_url = f"/api/v1/interview-sessions/{session['id']}/report"
    assert client.get(report_url, headers=cand).status_code == 409  # still in progress

    assert _answer_all(client, cand, session)["status"] == "TERMINE"
    response = client.get(report_url, headers=cand)

    assert response.status_code == 200, response.text
    report = response.json()
    by_category = {q["category"]: q for q in report["questions"]}
    assert (report["evaluated"], report["to_check"]) == (4, 1)
    assert report["score"] == 72 and report["level"] == "satisfaisant"

    motivation = by_category["motivation"]
    assert motivation["score"] == 3.56
    knowledge = motivation["criteria"][1]
    assert (knowledge["found"], knowledge["missing"]) == (["contenu", "debouches"], ["rythme"])
    assert by_category["projet"]["score"] == 0
    assert by_category["connaissances"]["score"] == 4

    reasoning = by_category["raisonnement"]
    assert reasoning["reliable"] is False and reasoning["score"] is None
    assert reasoning["reason"] == "Réponse en arabe ou en arabizi : à évaluer par un responsable."

    assert "Définition correcte (connaissances)" in report["strengths"]
    assert "Rôle et collaboration (communication)" in report["strengths"]
    assert any(d.startswith("Projet clair (projet) : non abordé") and "metier vise" in d for d in report["difficulties"])
    assert report["summary"].startswith("Niveau satisfaisant (72/100) sur 4 réponse(s) évaluée(s).")
    assert "1 réponse(s) à vérifier par un responsable." in report["summary"]
    assert "ne modifie pas la préinscription" in report["notice"]


def test_report_access_and_abandoned_interview(client, db_session):
    w, cand, session = _start(client, db_session, "abandon@example.com")
    make_candidate(db_session, "other@example.com")
    make_staff(db_session, "ent.iit@example.com", w.iit, ["entretien"])
    make_staff(db_session, "ent.isb@example.com", w.isb, ["entretien"])
    other, iit, isb = (login(client, e) for e in ("other@example.com", "ent.iit@example.com", "ent.isb@example.com"))
    sid = session["id"]
    client.post(f"/api/v1/interview-sessions/{sid}/answers", headers=cand, json={"answer": ANSWERS["motivation"]})
    client.post(f"/api/v1/interview-sessions/{sid}/abandon", headers=cand)

    report = client.get(f"/api/v1/interview-sessions/{sid}/report", headers=iit)

    assert report.status_code == 200, report.text
    body = report.json()
    assert body["status"] == "ABANDONNE"
    assert (body["evaluated"], body["to_check"]) == (1, 4)
    assert body["level"] == "non évaluable" and body["score"] is None
    assert [q["reason"] for q in body["questions"][1:]] == ["Pas de réponse."] * 4
    assert client.get(f"/api/v1/interview-sessions/{sid}/report", headers=other).status_code == 404
    assert client.get(f"/api/v1/interview-sessions/{sid}/report", headers=isb).status_code == 404
    assert client.get("/api/v1/interview-sessions/999999/report", headers=iit).status_code == 404
