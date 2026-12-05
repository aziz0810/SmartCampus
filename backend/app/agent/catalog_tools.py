"""Read-only catalog tools connected directly to the existing SA-20/21 catalog API services."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.agent.config_service import enabled_source_keys, is_catalog_row_allowed
from app.agent.registry import AgentActorContext, AgentToolSpec, ToolRegistry
from app.models.catalog import ADMISSION_ROUTES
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
            return [detail.model_dump(mode="json")]
        except CatalogNotFound:
            return []

    page = catalog_service.list_formations(
        db,
        institution=institution,
        kind=None,
        q=formation_query,
        page=1,
        size=10,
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
            return [catalog_service.get_formation(db, exact[0].id).model_dump(mode="json")]

    return [
        catalog_service.get_formation(db, item.id).model_dump(mode="json")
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
    page = catalog_service.list_formations(
        db,
        institution=args.institution,
        kind=args.kind,
        q=args.q,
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
    if not items:
        return {
            "found": False,
            "count": 0,
            "total": 0,
            "formations": [],
            "sources": [],
            "message": "Aucune formation publiée trouvée pour ces critères dans les sources autorisées.",
        }
    return {
        "found": True,
        "count": len(items),
        "total": len(items),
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
            }
            for d in details
        ],
    }


def _handle_get_tuition_fees(
    db: Session, _actor: AgentActorContext, args: TuitionFeesArgs
) -> dict[str, Any]:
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
