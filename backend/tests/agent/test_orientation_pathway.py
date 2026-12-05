"""Tests for the personalized orientation pathway (Task 1)."""

from __future__ import annotations

import json
from decimal import Decimal

from sqlalchemy import select

from app.models import (
    AdmissionCondition,
    AdmissionConditionQualification,
    Formation,
    FormationPrerequisite,
    Institution,
    Qualification,
    Specialty,
    TuitionFee,
)


def _seed_orientation_catalog(db_session) -> dict:
    iit = db_session.scalar(select(Institution).where(Institution.code == "IIT-ORI"))
    if iit is None:
        iit = Institution(code="IIT-ORI", name="IIT Orientation")
        db_session.add(iit)
    isb = db_session.scalar(select(Institution).where(Institution.code == "ISB-ORI"))
    if isb is None:
        isb = Institution(code="ISB-ORI", name="ISB Orientation")
        db_session.add(isb)
    db_session.flush()

    f_info = Formation(
        institution_id=iit.id,
        code="ing-info-ori",
        name="Cycle Ingénieur Informatique et IA",
        kind="ingenieur",
        description="Développement logiciel, intelligence artificielle et génie informatique.",
        is_demo=False,
    )
    f_fin = Formation(
        institution_id=isb.id,
        code="lic-fin-ori",
        name="Licence en Finance et Comptabilité",
        kind="licence",
        description="Gestion financière, audit et comptabilité d'entreprise.",
        is_demo=False,
    )
    qual_bac = Qualification(
        code="bac-sc-ori", name="Baccalauréat Sciences Informatiques", kind="bac"
    )
    db_session.add_all([f_info, f_fin, qual_bac])
    db_session.flush()

    db_session.add(
        Specialty(
            formation_id=f_info.id,
            code="ia-ori",
            name="Intelligence Artificielle",
            is_demo=False,
        )
    )
    db_session.add(
        FormationPrerequisite(
            formation_id=f_info.id,
            description="Bases solides en mathématiques et algorithmique.",
            is_demo=False,
        )
    )
    cond_info = AdmissionCondition(
        formation_id=f_info.id,
        entry_year=1,
        route="bac",
        min_average=Decimal("12.50"),
        academic_year="2026-2027",
        description="Admission sur dossier après Bac scientifique.",
        is_demo=False,
    )
    cond_fin = AdmissionCondition(
        formation_id=f_fin.id,
        entry_year=1,
        route="bac",
        min_average=Decimal("10.00"),
        academic_year="2026-2027",
        description="Admission ouverte aux bacheliers économie/gestion.",
        is_demo=False,
    )
    fee_info = TuitionFee(
        formation_id=f_info.id,
        academic_year="2026-2027",
        fee_type="annuel",
        amount=Decimal("7200.00"),
        currency="TND",
        is_demo=False,
    )
    db_session.add_all([cond_info, cond_fin, fee_info])
    db_session.flush()
    db_session.add(
        AdmissionConditionQualification(
            admission_condition_id=cond_info.id, qualification_id=qual_bac.id
        )
    )
    db_session.flush()
    return {"f_info": f_info, "f_fin": f_fin, "qual_bac": qual_bac}


def test_incomplete_profile_returns_409_and_targeted_question(
    make_agent_client, db_session
) -> None:
    _seed_orientation_catalog(db_session)
    client, _ = make_agent_client([])

    cand = client.post(
        "/api/v1/auth/register",
        json={
            "email": "ori.incomplete@example.com",
            "full_name": "Ines Orientation",
            "password": "PasswordOri123!",
        },
    ).json()
    headers = {"Authorization": f"Bearer {cand['access_token']}"}

    # Empty profile -> 409 asking for all 4 core fields
    r1 = client.get("/api/v1/candidates/me/recommendations", headers=headers)
    assert r1.status_code == 409
    d1 = r1.json()["detail"]
    assert set(d1["missing_fields"]) == {"diplome", "niveau", "domaine", "objectifs"}
    assert "pouvez-vous me préciser" in d1["follow_up_question"].lower()

    # Partial profile (niveau only) -> 409 asking only for remaining fields
    client.patch(
        "/api/v1/candidates/me",
        headers=headers,
        json={"academic_level": "Terminale"},
    )
    r2 = client.get("/api/v1/candidates/me/recommendations", headers=headers)
    assert r2.status_code == 409
    d2 = r2.json()["detail"]
    assert "niveau" not in d2["missing_fields"]
    assert "domaine" in d2["missing_fields"]
    assert "objectifs" in d2["missing_fields"]


def test_complete_profile_compares_prerequisites_and_explains_recommendations(
    make_agent_client, db_session
) -> None:
    seeded = _seed_orientation_catalog(db_session)
    client, _ = make_agent_client([])

    cand = client.post(
        "/api/v1/auth/register",
        json={
            "email": "ori.complete@example.com",
            "full_name": "Mehdi Orientation",
            "password": "PasswordOri456!",
        },
    ).json()
    headers = {"Authorization": f"Bearer {cand['access_token']}"}

    # Save complete CandidateProfile including linked Qualification
    patch = client.patch(
        "/api/v1/candidates/me",
        headers=headers,
        json={
            "qualification_id": seeded["qual_bac"].id,
            "academic_level": "Terminale",
            "interests": ["informatique", "intelligence artificielle"],
            "career_goal": "Devenir ingénieur en intelligence artificielle",
        },
    )
    assert patch.status_code == 200

    # Eligible average (14.5 >= 12.5)
    recs = client.get(
        "/api/v1/candidates/me/recommendations?moyenne=14.5", headers=headers
    )
    assert recs.status_code == 200
    body = recs.json()
    assert body["profile_complete"] is True
    assert len(body["recommendations"]) >= 1
    top = body["recommendations"][0]
    assert top["formation_id"] == seeded["f_info"].id
    assert top["eligibility_status"] == "eligible"
    assert top["score"] >= 70
    assert top["matched_criteria"]
    assert top["prerequisites_to_check"]
    assert "7200.00 TND" in (top["tuition_preview"] or "")

    # Average below min_average (9.5 < 12.5) flags prerequis_non_remplis on f_info
    low_avg = client.get(
        "/api/v1/candidates/me/recommendations?moyenne=9.5", headers=headers
    )
    assert low_avg.status_code == 200
    info_rec = next(
        r
        for r in low_avg.json()["recommendations"]
        if r["formation_id"] == seeded["f_info"].id
    )
    assert info_rec["eligibility_status"] == "prerequis_non_remplis"


def test_agent_orientation_tool_asks_question_then_recommends(
    make_agent_client, db_session
) -> None:
    _seed_orientation_catalog(db_session)
    plan_incomplete = json.dumps(
        {
            "detected_language": "fr",
            "intent": "orientation",
            "tool_calls": [
                {
                    "tool": "recommend_formations",
                    "arguments": {"domaine": "informatique"},
                }
            ],
        }
    )
    plan_complete = json.dumps(
        {
            "detected_language": "fr",
            "intent": "orientation",
            "tool_calls": [
                {
                    "tool": "recommend_formations",
                    "arguments": {
                        "diplome": "Baccalauréat Sciences Informatiques",
                        "niveau": "Terminale",
                        "domaine": "informatique et intelligence artificielle",
                        "objectifs": "devenir ingénieur informatique",
                    },
                }
            ],
        }
    )
    client, provider = make_agent_client(
        [
            plan_incomplete,
            "Pouvez-vous préciser votre diplôme, votre niveau et vos objectifs ?",
            plan_complete,
            "Je vous recommande le Cycle Ingénieur Informatique et IA.",
        ]
    )

    # Turn 1: incomplete -> grounded False + synthesis sees follow_up_question
    r1 = client.post(
        "/api/v1/agent/chat",
        json={"message": "Je m'intéresse à l'informatique, que me conseillez-vous ?"},
    )
    assert r1.status_code == 200
    assert r1.json()["grounded"] is False
    assert "follow_up_question" in provider.calls[1][1]["content"]

    # Turn 2: complete -> grounded True + real recommendation in synthesis context
    r2 = client.post(
        "/api/v1/agent/chat",
        json={
            "message": "Je suis en Terminale Bac Sciences Informatiques et je veux devenir ingénieur informatique."
        },
    )
    assert r2.status_code == 200
    assert r2.json()["grounded"] is True
    assert "Cycle Ingénieur Informatique et IA" in provider.calls[3][1]["content"]
