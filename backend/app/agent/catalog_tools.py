"""Read-only catalog tools connected directly to the existing SA-20/21 catalog API services."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.config_service import enabled_source_keys, is_catalog_row_allowed
from app.agent.registry import AgentActorContext, AgentToolSpec, ToolRegistry
from app.models.catalog import (
    ADMISSION_ROUTES,
    Formation,
    FormationPrerequisite,
    Institution,
    Specialty,
    TuitionFee,
)
from app.schemas.catalog import ACADEMIC_YEAR_PATTERN, InstitutionOut
from app.services import catalog as catalog_service
from app.services.catalog import CatalogNotFound


class EmptyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchFormationsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    institution: str | None = Field(
        default=None, max_length=20, description="Code établissement, ex: IIT ou ISB"
    )
    kind: str | None = Field(
        default=None, max_length=50, description="Type: licence, prepa, ingenieur, master..."
    )
    q: str | None = Field(
        default=None, max_length=100, description="Mot-clé de recherche dans le nom ou code"
    )


class FormationLookupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    formation_id: int | None = Field(default=None, ge=1, description="Identifiant numérique")
    formation_query: str | None = Field(
        default=None, max_length=100, description="Nom ou mot-clé de la formation"
    )
    institution: str | None = Field(
        default=None, max_length=20, description="Code établissement optionnel (IIT ou ISB)"
    )


class TuitionFeesArgs(FormationLookupArgs):
    academic_year: str | None = Field(
        default=None,
        pattern=ACADEMIC_YEAR_PATTERN,
        description="Année universitaire au format YYYY-YYYY, ex: 2026-2027",
    )


class ListAllTuitionFeesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    institution: str | None = Field(default=None, max_length=20, description="Code IIT ou ISB")
    academic_year: str | None = Field(
        default=None,
        pattern=ACADEMIC_YEAR_PATTERN,
        description="Année universitaire YYYY-YYYY, optionnelle",
    )


class AdmissionConditionsArgs(FormationLookupArgs):
    entry_year: int | None = Field(
        default=None, ge=1, le=10, description="Année d'entrée visée (1, 2, 3...)"
    )
    route: str | None = Field(
        default=None,
        description=f"Voie d'admission: {', '.join(ADMISSION_ROUTES)}",
    )


class ListProgramsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    institution: str | None = Field(default=None, max_length=20, description="Code IIT ou ISB")
    formation_id: int | None = Field(default=None, ge=1, description="ID de formation")
    academic_year: str | None = Field(
        default=None, pattern=ACADEMIC_YEAR_PATTERN, description="Année YYYY-YYYY"
    )


_PLACEHOLDER_SPECIALTY_NAMES = {"general", "général", "generale", "générale"}


def _is_placeholder_specialty(name: str) -> bool:
    return name.strip().casefold() in _PLACEHOLDER_SPECIALTY_NAMES


def _review_required(source_note: str | None) -> bool:
    return bool(source_note and "needs_review=true" in source_note.casefold())


def _source_url(source_note: str | None) -> str | None:
    if not source_note or not source_note.startswith("Source: "):
        return None
    candidate = source_note.removeprefix("Source: ").split(";", 1)[0].strip()
    parsed = urlsplit(candidate)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return None
    return candidate


def _consulted_on(source_note: str | None) -> str | None:
    if not source_note or "consulted " not in source_note:
        return None
    part = source_note.split("consulted ", 1)[1].split(";", 1)[0].strip()
    return part[:10] if len(part) >= 10 and part[4] == "-" and part[7] == "-" else None


def _decorate_formation_details(details: dict[str, Any]) -> dict[str, Any]:
    specialties = [
        specialty
        for specialty in details.get("specialties", [])
        if not _is_placeholder_specialty(str(specialty.get("name", "")))
    ]
    details["specialties"] = specialties
    details["specialty_details_available"] = bool(specialties)
    details["review_required"] = _review_required(details.get("source_note"))
    return details


def _normalize_ascii(value: str) -> str:
    import unicodedata
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _normalize_institution_code(institution: str | None) -> str | None:
    if not institution:
        return None
    val = _normalize_ascii(institution).strip()
    if not val:
        return None
    if "iit" in val or "sfax" in val or "institut international" in val:
        return "iit"
    if "isb" in val or "business" in val:
        return "isb"
    return val


_ARABIC_TO_CATALOG_TOKENS: tuple[tuple[str, str], ...] = (
    ("المعلوماتية", "informatique"),
    ("معلوماتية", "informatique"),
    ("تحضيري", "prepa"),
    ("الميكانيك", "mecanique"),
    ("المدنية", "civil"),
    ("الصناعية", "industriel"),
    ("هندسة", "ingenieur"),
    ("مالية", "finance"),
    ("محاسبة", "comptabilite"),
    ("قانون", "droit"),
)

_STOP_TOKENS = frozenset({
    "de", "du", "des", "en", "et", "la", "le", "les", "un", "une", "a", "au", "aux",
    "at", "in", "of", "the", "and", "for", "with", "to",
    "sfax", "tunisie", "tunisia", "iit", "isb", "formation", "formations",
    "programme", "programmes", "program", "programs", "cycle",
})


def _fuzzy_find_formations(
    db: Session,
    *,
    institution: str | None,
    kind: str | None,
    query: str | None,
    enabled: set[str],
) -> list[FormationSummary]:
    """Accent-insensitive, multilingual token fallback when SQL ILIKE misses."""
    inst_code = _normalize_institution_code(institution)
    all_page = catalog_service.list_formations(
        db, institution=inst_code, kind=kind, q=None, page=1, size=200
    )
    allowed = [
        item
        for item in all_page.items
        if is_catalog_row_allowed(
            enabled,
            institution_code=item.institution.code,
            is_demo=item.is_demo,
        )
    ]
    if not query or not query.strip():
        return allowed
    augmented = query
    for ar_term, fr_tok in _ARABIC_TO_CATALOG_TOKENS:
        if ar_term in query:
            augmented += f" {fr_tok}"
    q_tokens = [
        t
        for t in _normalize_ascii(augmented).split()
        if len(t) >= 2 and t not in _STOP_TOKENS and t.isascii()
    ]
    if not q_tokens:
        return allowed
    min_hits = len(q_tokens) if len(q_tokens) <= 2 else max(2, (len(q_tokens) * 2 + 2) // 3)
    scored: list[tuple[int, FormationSummary]] = []
    for item in allowed:
        haystack = _normalize_ascii(f"{item.code} {item.name} {item.kind}")
        hits = sum(1 for tok in q_tokens if tok in haystack)
        if hits >= min_hits:
            scored.append((hits, item))
    scored.sort(key=lambda pair: (-pair[0], pair[1].id))
    if not scored:
        return []
    best_hits = scored[0][0]
    return [item for hits, item in scored if hits >= best_hits]


def _resolve_formations(
    db: Session,
    *,
    formation_id: int | None,
    formation_query: str | None,
    institution: str | None,
) -> list[dict[str, Any]]:
    enabled = enabled_source_keys(db)
    if formation_id is not None:
        try:
            detail = catalog_service.get_formation(db, formation_id)
            if not is_catalog_row_allowed(
                enabled,
                institution_code=detail.institution.code,
                is_demo=detail.is_demo,
            ):
                return []
            return [_decorate_formation_details(detail.model_dump(mode="json"))]
        except CatalogNotFound:
            return []

    inst_norm = _normalize_institution_code(institution)
    page = catalog_service.list_formations(
        db,
        institution=inst_norm,
        kind=None,
        q=formation_query,
        page=1,
        size=1000,
    )
    allowed_items = [
        item
        for item in page.items
        if is_catalog_row_allowed(
            enabled,
            institution_code=item.institution.code,
            is_demo=item.is_demo,
        )
    ]
    if not allowed_items and formation_query:
        allowed_items = _fuzzy_find_formations(
            db, institution=institution, kind=None, query=formation_query, enabled=enabled
        )
    if not allowed_items:
        return []

    # Prefer exact code/name match if multiple candidates appear
    if formation_query:
        needle = formation_query.strip().casefold()
        exact = [
            item
            for item in allowed_items
            if item.code.casefold() == needle or item.name.casefold() == needle
        ]
        if exact:
            return [_decorate_formation_details(catalog_service.get_formation(db, exact[0].id).model_dump(mode="json"))]

    return [
        _decorate_formation_details(catalog_service.get_formation(db, item.id).model_dump(mode="json"))
        for item in allowed_items[:3]
    ]


def _handle_list_institutions(
    db: Session, _actor: AgentActorContext, _args: EmptyArgs
) -> dict[str, Any]:
    enabled = enabled_source_keys(db)
    rows = [
        InstitutionOut.model_validate(inst).model_dump(mode="json")
        for inst in catalog_service.list_institutions(db)
        if not (
            (inst.code.casefold().startswith("iit") and "institution_iit" not in enabled)
            or (inst.code.casefold().startswith("isb") and "institution_isb" not in enabled)
        )
    ]
    return {
        "found": bool(rows),
        "count": len(rows),
        "institutions": rows,
        "sources": [
            {"type": "institution", "id": r["id"], "code": r["code"], "name": r["name"], "is_demo": False}
            for r in rows
        ],
    }


def _handle_search_formations(
    db: Session, _actor: AgentActorContext, args: SearchFormationsArgs
) -> dict[str, Any]:
    enabled = enabled_source_keys(db)
    inst_norm = _normalize_institution_code(args.institution)
    page = catalog_service.list_formations(
        db,
        institution=inst_norm,
        kind=args.kind,
        q=args.q,
        page=1,
        size=1000,
    )
    summaries = [
        item.model_dump(mode="json")
        for item in page.items
        if is_catalog_row_allowed(
            enabled,
            institution_code=item.institution.code,
            is_demo=item.is_demo,
        )
    ]
    if not summaries and args.q:
        fuzzy = _fuzzy_find_formations(
            db, institution=args.institution, kind=args.kind, query=args.q, enabled=enabled
        )
        summaries = [item.model_dump(mode="json") for item in fuzzy]
    visible_total = len(summaries)
    items = summaries[:50]
    if not items:
        return {
            "found": False,
            "count": 0,
            "total": 0,
            "formations": [],
            "sources": [],
            "message": "Aucune formation publiée trouvée pour ces critères dans les sources autorisées.",
        }
    item_ids = [item["id"] for item in items]
    provenance_by_id = {
        row.id: row
        for row in db.scalars(select(Formation).where(Formation.id.in_(item_ids))).all()
    }
    specialties_by_formation: dict[int, list[dict[str, Any]]] = {item_id: [] for item_id in item_ids}
    specialty_rows = db.execute(
        select(Specialty.formation_id, Specialty.id, Specialty.code, Specialty.name)
        .where(Specialty.formation_id.in_(item_ids))
        .order_by(Specialty.formation_id, Specialty.name)
    ).all()
    for formation_id, specialty_id, code, name in specialty_rows:
        if not _is_placeholder_specialty(name):
            specialties_by_formation[formation_id].append(
                {"id": specialty_id, "code": code, "name": name}
            )
    prereqs_by_formation: dict[int, list[str]] = {item_id: [] for item_id in item_ids}
    prereq_rows = db.execute(
        select(FormationPrerequisite.formation_id, FormationPrerequisite.description)
        .where(
            FormationPrerequisite.formation_id.in_(item_ids),
            FormationPrerequisite.is_demo.is_(False),
        )
    ).all()
    for formation_id, prereq_desc in prereq_rows:
        prereqs_by_formation[formation_id].append(prereq_desc)

    for item in items:
        source_row = provenance_by_id.get(item["id"])
        source_note = source_row.source_note if source_row is not None else None
        item["source_url"] = _source_url(source_note)
        item["consulted_on"] = _consulted_on(source_note)
        item["review_required"] = _review_required(source_note)
        item["specialties"] = specialties_by_formation[item["id"]]
        item["specialty_details_available"] = bool(item["specialties"])
        item["prerequisites"] = prereqs_by_formation[item["id"]]
    return {
        "found": True,
        "count": len(items),
        "total": visible_total,
        "truncated_count": max(visible_total - len(items), 0),
        "is_demo_present": any(i["is_demo"] for i in items),
        "formations": items,
        "sources": [
            {
                "type": "formation",
                "id": i["id"],
                "code": i["code"],
                "name": i["name"],
                "institution": i["institution"]["code"],
                "is_demo": i["is_demo"],
                "review_required": i["review_required"],
                "source_url": i["source_url"],
                "consulted_on": i["consulted_on"],
            }
            for i in items
        ],
    }


def _handle_get_formation_details(
    db: Session, _actor: AgentActorContext, args: FormationLookupArgs
) -> dict[str, Any]:
    details = _resolve_formations(
        db,
        formation_id=args.formation_id,
        formation_query=args.formation_query,
        institution=args.institution,
    )
    if not details:
        return {
            "found": False,
            "formations": [],
            "sources": [],
            "message": "Formation introuvable dans le catalogue.",
        }
    return {
        "found": True,
        "count": len(details),
        "is_demo_present": any(d["is_demo"] for d in details),
        "formations": details,
        "sources": [
            {
                "type": "formation",
                "id": d["id"],
                "code": d["code"],
                "name": d["name"],
                "institution": d["institution"]["code"],
                "is_demo": d["is_demo"],
                "review_required": d["review_required"],
                "source_url": _source_url(d.get("source_note")),
            }
            for d in details
        ],
    }


def _handle_get_tuition_fees(
    db: Session, _actor: AgentActorContext, args: TuitionFeesArgs
) -> dict[str, Any]:
    if args.formation_id is None and not (args.formation_query or "").strip():
        return {
            "found": False,
            "items": [],
            "sources": [],
            "message": "A specific formation is required for this lookup. Use list_all_tuition_fees to ask for prices across formations.",
        }
    formations = _resolve_formations(
        db,
        formation_id=args.formation_id,
        formation_query=args.formation_query,
        institution=args.institution,
    )
    if not formations:
        return {
            "found": False,
            "items": [],
            "sources": [],
            "message": "Aucune formation correspondante trouvée pour consulter les tarifs.",
        }

    results = []
    sources = []
    any_fee = False
    for f in formations:
        fees = [
            fee.model_dump(mode="json")
            for fee in catalog_service.list_tuition_fees(
                db, f["id"], academic_year=args.academic_year
            )
        ]
        if fees:
            any_fee = True
        results.append(
            {
                "formation_id": f["id"],
                "formation_name": f["name"],
                "institution": f["institution"]["code"],
                "fees": fees,
            }
        )
        sources.append(
            {
                "type": "tuition_fees",
                "id": f["id"],
                "code": f["code"],
                "name": f["name"],
                "institution": f["institution"]["code"],
                "is_demo": any(fee["is_demo"] for fee in fees) if fees else f["is_demo"],
            }
        )

    return {
        "found": any_fee,
        "formations_checked": len(results),
        "is_demo_present": any(fee["is_demo"] for r in results for fee in r["fees"]),
        "items": results,
        "sources": sources if any_fee else [],
        "message": (
            None
            if any_fee
            else "Aucun tarif publié n'est enregistré pour cette formation."
        ),
    }


def _handle_list_all_tuition_fees(
    db: Session, _actor: AgentActorContext, args: ListAllTuitionFeesArgs
) -> dict[str, Any]:
    enabled = enabled_source_keys(db)
    statement = (
        select(TuitionFee, Formation, Institution)
        .join(Formation, Formation.id == TuitionFee.formation_id)
        .join(Institution, Institution.id == Formation.institution_id)
        .order_by(Institution.code, Formation.name, TuitionFee.academic_year.desc(), TuitionFee.fee_type)
    )
    if args.institution:
        statement = statement.where(func.lower(Institution.code) == args.institution.casefold())
    if args.academic_year:
        statement = statement.where(TuitionFee.academic_year == args.academic_year)

    official_rows: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    demo_rows_excluded = 0
    source_filtered_count = 0
    review_required_count = 0
    for fee, formation, institution in db.execute(statement).all():
        if fee.is_demo or formation.is_demo:
            demo_rows_excluded += 1
            continue
        allowed = is_catalog_row_allowed(
            enabled,
            institution_code=institution.code,
            is_demo=False,
        )
        if not allowed:
            source_filtered_count += 1
            continue
        review_required = _review_required(fee.source_note) or _review_required(formation.source_note)
        if review_required:
            review_required_count += 1
        official_rows.append(
            {
                "formation_id": formation.id,
                "formation_name": formation.name,
                "institution": institution.code,
                "academic_year": fee.academic_year,
                "fee_type": fee.fee_type,
                "amount": str(fee.amount),
                "currency": fee.currency,
                "review_required": review_required,
            }
        )
        sources.append(
            {
                "type": "tuition_fee",
                "id": fee.id,
                "code": formation.code,
                "name": f"{formation.name} — {fee.fee_type} ({fee.academic_year})",
                "institution": institution.code,
                "is_demo": False,
                "review_required": review_required,
                "source_url": _source_url(fee.source_note) or _source_url(formation.source_note),
            }
        )

    found = bool(official_rows)
    return {
        "found": found,
        "recorded_count": len(official_rows),
        "review_required_count": review_required_count,
        "demo_rows_excluded": demo_rows_excluded,
        "source_filtered_count": source_filtered_count,
        "items": official_rows,
        "sources": sources if found else [],
        "message": None if found else "No verified non-demo tuition-fee rows are recorded for these filters; this does not mean tuition is free.",
    }


def _handle_get_admission_conditions(
    db: Session, _actor: AgentActorContext, args: AdmissionConditionsArgs
) -> dict[str, Any]:
    if args.route is not None and args.route not in ADMISSION_ROUTES:
        return {
            "found": False,
            "items": [],
            "sources": [],
            "message": f"Voie d'admission invalide. Valeurs autorisées : {', '.join(ADMISSION_ROUTES)}.",
        }

    formations = _resolve_formations(
        db,
        formation_id=args.formation_id,
        formation_query=args.formation_query,
        institution=args.institution,
    )
    if not formations:
        return {
            "found": False,
            "items": [],
            "sources": [],
            "message": "Aucune formation correspondante trouvée pour les conditions d'admission.",
        }

    results = []
    sources = []
    any_condition = False
    for f in formations:
        conditions = [
            c.model_dump(mode="json")
            for c in catalog_service.list_admission_conditions(
                db, f["id"], entry_year=args.entry_year, route=args.route
            )
        ]
        if conditions:
            any_condition = True
        results.append(
            {
                "formation_id": f["id"],
                "formation_name": f["name"],
                "institution": f["institution"]["code"],
                "prerequisites": f.get("prerequisites", []),
                "conditions": conditions,
            }
        )
        sources.append(
            {
                "type": "admission_conditions",
                "id": f["id"],
                "code": f["code"],
                "name": f["name"],
                "institution": f["institution"]["code"],
                "is_demo": any(c["is_demo"] for c in conditions) if conditions else f["is_demo"],
            }
        )

    return {
        "found": any_condition,
        "formations_checked": len(results),
        "is_demo_present": any(c["is_demo"] for r in results for c in r["conditions"]),
        "items": results,
        "sources": sources if any_condition else [],
        "message": (
            None
            if any_condition
            else "Aucune condition d'admission publiée n'est enregistrée pour ces critères."
        ),
    }


def _handle_list_programs(
    db: Session, _actor: AgentActorContext, args: ListProgramsArgs
) -> dict[str, Any]:
    enabled = enabled_source_keys(db)
    page = catalog_service.list_programs(
        db,
        institution=args.institution,
        formation_id=args.formation_id,
        specialty_id=None,
        academic_year=args.academic_year,
        page=1,
        size=20,
    )
    items = [
        item.model_dump(mode="json")
        for item in page.items
        if is_catalog_row_allowed(
            enabled,
            institution_code=item.institution.code,
            is_demo=item.is_demo,
        )
    ][:10]
    return {
        "found": bool(items),
        "count": len(items),
        "total": len(items),
        "is_demo_present": any(i["is_demo"] for i in items),
        "programs": items,
        "sources": [
            {
                "type": "program",
                "id": i["id"],
                "name": f"{i['formation']['name']} — {i['specialty']['name']} ({i['academic_year']})",
                "institution": i["institution"]["code"],
                "is_demo": i["is_demo"],
            }
            for i in items
        ],
    }


def register_catalog_tools(registry: ToolRegistry) -> None:
    public_actors = frozenset({"visitor", "candidat", "responsable"})

    registry.register(
        AgentToolSpec(
            name="list_institutions",
            description="Lister les établissements disponibles dans SmartCampus (ex: IIT, ISB).",
            args_schema=EmptyArgs,
            handler=_handle_list_institutions,
            allowed_actors=public_actors,
            mutating=False,
            grounding_source=True,
        )
    )
    registry.register(
        AgentToolSpec(
            name="search_formations",
            description="Rechercher des formations publiées par établissement (IIT/ISB), type (licence, prepa, ingenieur, master) ou mot-clé.",
            args_schema=SearchFormationsArgs,
            handler=_handle_search_formations,
            allowed_actors=public_actors,
            mutating=False,
            grounding_source=True,
        )
    )
    registry.register(
        AgentToolSpec(
            name="get_formation_details",
            description="Obtenir les détails d'une formation (description, spécialités, prérequis) par formation_id ou formation_query.",
            args_schema=FormationLookupArgs,
            handler=_handle_get_formation_details,
            allowed_actors=public_actors,
            mutating=False,
            grounding_source=True,
        )
    )
    registry.register(
        AgentToolSpec(
            name="get_formation_tuition_fees",
            description="Obtenir les tarifs / frais de scolarité publiés d'une formation par formation_id ou formation_query (et année optionnelle).",
            args_schema=TuitionFeesArgs,
            handler=_handle_get_tuition_fees,
            allowed_actors=public_actors,
            mutating=False,
            grounding_source=True,
        )
    )
    registry.register(
        AgentToolSpec(
            name="list_all_tuition_fees",
            description="Lister tous les tarifs non fictifs enregistrés, éventuellement filtrés par établissement ou année. Les lignes de démonstration sont exclues; un résultat vide ne signifie pas que les études sont gratuites.",
            args_schema=ListAllTuitionFeesArgs,
            handler=_handle_list_all_tuition_fees,
            allowed_actors=public_actors,
            mutating=False,
            grounding_source=True,
        )
    )
    registry.register(
        AgentToolSpec(
            name="get_formation_admission_conditions",
            description="Obtenir les conditions d'admission et diplômes acceptés d'une formation par formation_id ou formation_query.",
            args_schema=AdmissionConditionsArgs,
            handler=_handle_get_admission_conditions,
            allowed_actors=public_actors,
            mutating=False,
            grounding_source=True,
        )
    )
    registry.register(
        AgentToolSpec(
            name="list_programs",
            description="Consulter les programmes publiés (durée en semestres, spécialité, année universitaire).",
            args_schema=ListProgramsArgs,
            handler=_handle_list_programs,
            allowed_actors=public_actors,
            mutating=False,
            grounding_source=True,
        )
    )
