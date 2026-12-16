"""Personalized orientation workflow: profile completeness check, prerequisite comparison, and explained recommendations."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.config_service import enabled_source_keys, is_catalog_row_allowed
from app.agent.registry import AgentActorContext, AgentToolSpec, ToolRegistry
from app.models.applications import CandidateProfile
from app.models.catalog import (
    AdmissionCondition,
    AdmissionConditionQualification,
    Formation,
    FormationPrerequisite,
    Institution,
    Qualification,
    Specialty,
    TuitionFee,
)

REQUIRED_ORIENTATION_FIELDS = ("diplome", "niveau", "domaine", "objectifs")

_FIELD_PROMPTS = {
    "diplome": "votre diplôme actuel ou en cours (ex. Baccalauréat, Prépa, Licence, Master)",
    "niveau": "votre niveau d'études actuel (ex. Terminale, Bac+2, Bac+3)",
    "domaine": "le domaine ou les matières qui vous intéressent (ex. informatique, IA, gestion, finance)",
    "objectifs": "vos objectifs professionnels ou de poursuite d'études (ex. devenir ingénieur logiciel, travailler en data science)",
}


def _norm(text: str | None) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return ascii_only.casefold().strip()


def _tokens(text: str | None) -> set[str]:
    cleaned = _norm(text)
    raw = re.findall(r"[a-z0-9]{3,}", cleaned)
    stopwords = {"les", "des", "pour", "avec", "dans", "une", "est", "qui", "sur", "par", "mon", "mes", "etre", "faire"}
    return {tok for tok in raw if tok not in stopwords}


def _review_required(row: Any) -> bool:
    source_note = getattr(row, "source_note", None)
    return bool(source_note and "needs_review=true" in source_note.casefold())


def _infer_route(diplome: str | None, niveau: str | None) -> str | None:
    text = f"{_norm(diplome)} {_norm(niveau)}"
    if any(k in text for k in ("prepa", "preparatoire", "mp", "pc", "pt")):
        return "prepa"
    if any(k in text for k in ("master", "m1", "m2", "bac+4", "bac+5")):
        return "master"
    if any(k in text for k in ("licence", "bachelor", "bac+3", "l3", "l2")):
        return "licence"
    if any(k in text for k in ("bac", "terminale", "lycee")):
        return "bac"
    return None


def _infer_target_kinds(route: str | None, niveau: str | None, objectifs: str | None) -> set[str]:
    text = f"{_norm(niveau)} {_norm(objectifs)}"
    targets: set[str] = set()
    if route == "bac":
        targets.update({"licence", "prepa", "ingenieur"})
    elif route == "prepa":
        targets.update({"ingenieur", "licence"})
    elif route == "licence":
        targets.update({"master", "ingenieur"})
    elif route == "master":
        targets.add("master")

    if "ingenieur" in text or "cycle" in text:
        targets.add("ingenieur")
    if "licence" in text:
        targets.add("licence")
    if "master" in text:
        targets.add("master")
    if "prepa" in text:
        targets.add("prepa")
    return targets


class OrientationArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diplome: str | None = Field(
        default=None, max_length=255, description="Diplôme actuel ou préparé (Bac, Prépa, Licence...)"
    )
    niveau: str | None = Field(
        default=None, max_length=255, description="Niveau d'études (Terminale, Bac+2, Bac+3...)"
    )
    domaine: str | None = Field(
        default=None, max_length=255, description="Domaine d'intérêt ou spécialité (informatique, gestion...)"
    )
    objectifs: str | None = Field(
        default=None, max_length=1000, description="Objectifs professionnels ou académiques"
    )
    moyenne: float | None = Field(
        default=None, ge=0.0, le=20.0, description="Moyenne générale sur 20 (optionnel)"
    )
    institution: str | None = Field(
        default=None, max_length=20, description="Établissement souhaité (IIT ou ISB, optionnel)"
    )


@dataclass
class ResolvedOrientationProfile:
    diplome: str | None
    niveau: str | None
    domaine: str | None
    objectifs: str | None
    moyenne: float | None
    institution: str | None

    def missing_fields(self) -> list[str]:
        missing: list[str] = []
        for field_name in REQUIRED_ORIENTATION_FIELDS:
            val = getattr(self, field_name)
            if not val or not str(val).strip():
                missing.append(field_name)
        return missing

    def follow_up_question(self) -> str | None:
        missing = self.missing_fields()
        if not missing:
            return None
        prompts = [_FIELD_PROMPTS[f] for f in missing]
        if len(prompts) == 1:
            joined = prompts[0]
        else:
            joined = ", ".join(prompts[:-1]) + f" et {prompts[-1]}"
        return (
            "Pour vous recommander les formations les plus adaptées et vérifier votre éligibilité, "
            f"pouvez-vous me préciser {joined} ?"
        )


def resolve_orientation_profile(
    db: Session,
    *,
    actor: AgentActorContext,
    args: OrientationArgs | None = None,
) -> ResolvedOrientationProfile:
    """Merge explicit arguments with the candidate's persisted CandidateProfile when logged in."""
    stored_diplome: str | None = None
    stored_niveau: str | None = None
    stored_domaine: str | None = None
    stored_objectifs: str | None = None

    if actor.user is not None:
        profile = db.scalar(
            select(CandidateProfile).where(CandidateProfile.user_id == actor.user.id)
        )
        if profile is not None:
            stored_niveau = profile.academic_level
            stored_objectifs = profile.career_goal
            if profile.qualification_id is not None:
                qual = db.get(Qualification, profile.qualification_id)
                if qual is not None:
                    stored_diplome = qual.name
            elif stored_niveau:
                inferred = _infer_route(None, stored_niveau)
                if inferred:
                    stored_diplome = inferred

            domain_parts = [
                *(profile.interests or []),
                *(profile.favorite_subjects or []),
            ]
            if domain_parts:
                stored_domaine = ", ".join(domain_parts)

    return ResolvedOrientationProfile(
        diplome=(args.diplome.strip() if args and args.diplome else None) or stored_diplome,
        niveau=(args.niveau.strip() if args and args.niveau else None) or stored_niveau,
        domaine=(args.domaine.strip() if args and args.domaine else None) or stored_domaine,
        objectifs=(args.objectifs.strip() if args and args.objectifs else None) or stored_objectifs,
        moyenne=args.moyenne if args else None,
        institution=args.institution.strip() if args and args.institution else None,
    )


def recommend_formations(
    db: Session,
    profile: ResolvedOrientationProfile,
    *,
    limit: int = 5,
) -> dict[str, Any]:
    """Compare a complete candidate profile against catalog formations & prerequisites."""
    missing = profile.missing_fields()
    if missing:
        return {
            "found": False,
            "profile_complete": False,
            "missing_fields": missing,
            "follow_up_question": profile.follow_up_question(),
            "recommendations": [],
            "sources": [],
        }

    enabled_sources = enabled_source_keys(db)
    rows = db.execute(
        select(Formation, Institution)
        .join(Institution, Institution.id == Formation.institution_id)
        .order_by(Institution.code, Formation.name)
    ).all()

    route = _infer_route(profile.diplome, profile.niveau)
    target_kinds = _infer_target_kinds(route, profile.niveau, profile.objectifs)
    domain_tokens = _tokens(profile.domaine)
    goal_tokens = _tokens(profile.objectifs)
    diplome_tokens = _tokens(profile.diplome)

    recommendations: list[dict[str, Any]] = []

    for formation, institution in rows:
        # Recommendation results are shown as real study options; fictional
        # demonstration rows must never compete with published formations.
        if formation.is_demo:
            continue
        if not is_catalog_row_allowed(
            enabled_sources,
            institution_code=institution.code,
            is_demo=formation.is_demo,
        ):
            continue
        if (
            profile.institution
            and institution.code.casefold() != profile.institution.casefold()
        ):
            continue

        specialties = list(
            db.scalars(
                select(Specialty).where(Specialty.formation_id == formation.id)
            ).all()
        )
        specialties = [
            specialty for specialty in specialties
            if not specialty.is_demo and specialty.name.strip().casefold() not in {"general", "général", "generale", "générale"}
        ]
        prerequisites = list(
            db.scalars(
                select(FormationPrerequisite).where(
                    FormationPrerequisite.formation_id == formation.id,
                    FormationPrerequisite.is_demo.is_(False),
                )
            ).all()
        )
        conditions = list(
            db.scalars(
                select(AdmissionCondition).where(
                    AdmissionCondition.formation_id == formation.id,
                    AdmissionCondition.is_demo.is_(False),
                )
            ).all()
        )
        fees = list(
            db.scalars(
                select(TuitionFee)
                .where(TuitionFee.formation_id == formation.id, TuitionFee.is_demo.is_(False))
                .order_by(TuitionFee.academic_year.desc())
            ).all()
        )
        fees = [fee for fee in fees if not _review_required(fee)]

        # Load accepted qualifications per condition
        cond_quals: dict[int, list[Qualification]] = {c.id: [] for c in conditions}
        if conditions:
            q_links = db.execute(
                select(AdmissionConditionQualification.admission_condition_id, Qualification)
                .join(
                    Qualification,
                    Qualification.id == AdmissionConditionQualification.qualification_id,
                )
                .where(AdmissionConditionQualification.admission_condition_id.in_(cond_quals))
            ).all()
            for cid, qual in q_links:
                cond_quals[cid].append(qual)

        score = 0
        matched_criteria: list[str] = []
        prerequisites_to_check: list[str] = [p.description for p in prerequisites]
        eligibility_status = "a_verifier"

        # 1. Diploma & admission route matching (up to 35 pts)
        route_matched = False
        qual_matched = False
        average_ok: bool | None = None
        min_avg_seen: Decimal | None = None

        for cond in conditions:
            if route and cond.route == route:
                route_matched = True
            for q in cond_quals.get(cond.id, []):
                q_tokens = _tokens(q.name) | _tokens(q.field) | {_norm(q.kind)}
                if (route and q.kind == route) or (diplome_tokens & q_tokens):
                    qual_matched = True
            if cond.min_average is not None:
                min_avg_seen = cond.min_average
                if profile.moyenne is not None:
                    if Decimal(str(profile.moyenne)) >= cond.min_average:
                        average_ok = True
                    elif average_ok is None:
                        average_ok = False

        if qual_matched:
            score += 35
            matched_criteria.append(
                f"Diplôme compatible avec les qualifications acceptées ({profile.diplome})."
            )
            eligibility_status = "eligible"
        elif route_matched:
            score += 28
            matched_criteria.append(
                f"Voie d'admission « {route} » ouverte pour cette formation."
            )
            eligibility_status = "eligible"
        elif conditions:
            prerequisites_to_check.append(
                "Vérifier l'éligibilité du diplôme par rapport aux voies publiées : "
                + ", ".join(sorted({c.route for c in conditions}))
                + "."
            )
        else:
            score += 10
            prerequisites_to_check.append(
                "Conditions d'admission détaillées non publiées : à confirmer avec l'établissement."
            )

        if average_ok is True and min_avg_seen is not None:
            matched_criteria.append(
                f"Moyenne ({profile.moyenne}/20) supérieure au seuil publié ({min_avg_seen}/20)."
            )
        elif average_ok is False and min_avg_seen is not None:
            score = max(0, score - 20)
            eligibility_status = "prerequis_non_remplis"
            prerequisites_to_check.append(
                f"Moyenne requise publiée : {min_avg_seen}/20 (moyenne indiquée : {profile.moyenne}/20)."
            )
        elif min_avg_seen is not None:
            prerequisites_to_check.append(
                f"Moyenne minimale publiée à vérifier : {min_avg_seen}/20."
            )

        # 2. Study level alignment (up to 20 pts)
        if formation.kind.casefold() in target_kinds:
            score += 20
            matched_criteria.append(
                f"Niveau « {profile.niveau} » cohérent avec un cursus de type {formation.kind}."
            )

        # 3. Domain & specialty overlap (up to 25 pts)
        catalog_text = " ".join(
            [
                formation.name,
                formation.description or "",
                *(s.name + " " + (s.description or "") for s in specialties),
                *(p.description for p in prerequisites),
            ]
        )
        catalog_tokens = _tokens(catalog_text)
        domain_overlap = domain_tokens & catalog_tokens
        if domain_overlap:
            pts = min(25, 12 + len(domain_overlap) * 5)
            score += pts
            matched_criteria.append(
                f"Domaine aligné sur : {', '.join(sorted(domain_overlap)[:4])}."
            )

        # 4. Career goals alignment (up to 20 pts)
        goal_overlap = goal_tokens & catalog_tokens
        if goal_overlap or (
            "ingenieur" in _norm(profile.objectifs) and formation.kind == "ingenieur"
        ):
            score += 20 if goal_overlap else 14
            matched_criteria.append(
                f"En phase avec vos objectifs (« {profile.objectifs} »)."
            )

        if score == 0:
            continue

        score = min(100, score)
        annual_fee = next((f for f in fees if f.fee_type == "annuel"), fees[0] if fees else None)
        justification_parts = list(matched_criteria)
        if prerequisites_to_check:
            justification_parts.append(
                f"À vérifier : {prerequisites_to_check[0]}"
            )
        if formation.is_demo:
            justification_parts.append("(Données catalogue de démonstration)")

        recommendations.append(
            {
                "formation_id": formation.id,
                "code": formation.code,
                "name": formation.name,
                "kind": formation.kind,
                "institution": institution.code,
                "score": score,
                "eligibility_status": eligibility_status,
                "matched_criteria": matched_criteria,
                "prerequisites_to_check": prerequisites_to_check,
                "specialties": [s.name for s in specialties],
                "tuition_preview": (
                    f"{annual_fee.amount} {annual_fee.currency} ({annual_fee.academic_year})"
                    if annual_fee
                    else None
                ),
                "justification": " ".join(justification_parts),
                "is_demo": formation.is_demo,
                "review_required": _review_required(formation),
            }
        )

    recommendations.sort(key=lambda r: (-r["score"], r["formation_id"]))
    top = recommendations[:limit]
    return {
        "found": bool(top),
        "profile_complete": True,
        "missing_fields": [],
        "follow_up_question": None,
        "profile_used": {
            "diplome": profile.diplome,
            "niveau": profile.niveau,
            "domaine": profile.domaine,
            "objectifs": profile.objectifs,
            "moyenne": profile.moyenne,
            "institution": profile.institution,
        },
        "recommendations": top,
        "sources": [
            {
                "type": "orientation_recommendation",
                "id": r["formation_id"],
                "code": r["code"],
                "name": r["name"],
                "institution": r["institution"],
                "is_demo": r["is_demo"],
                "review_required": r["review_required"],
            }
            for r in top
        ],
    }


def _handle_recommend_formations(
    db: Session, actor: AgentActorContext, args: OrientationArgs
) -> dict[str, Any]:
    resolved = resolve_orientation_profile(db, actor=actor, args=args)
    return recommend_formations(db, resolved)


def register_orientation_tool(registry: ToolRegistry) -> None:
    registry.register(
        AgentToolSpec(
            name="recommend_formations",
            description=(
                "Analyser le profil d'orientation du candidat (diplôme, niveau, domaine, objectifs), "
                "vérifier s'il est complet (sinon poser une question ciblée), comparer aux prérequis "
                "des formations et produire des recommandations expliquées."
            ),
            args_schema=OrientationArgs,
            handler=_handle_recommend_formations,
            allowed_actors=frozenset({"visitor", "candidat", "responsable"}),
            mutating=False,
            grounding_source=True,
        )
    )
