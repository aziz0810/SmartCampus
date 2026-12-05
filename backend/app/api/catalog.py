"""Catalog API (SA-20 formations/programmes, SA-21 tuition fees & admission).

Per the API design (doc 3), catalog reads are open to visitors, candidates
and responsables; lists are paginated with ``page``/``size``. Writes are for
responsables holding ``academique`` or ``administration`` on the institution.
"""

from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth.dependencies import ResponsibleUser
from app.db import get_db
from app.models.catalog import ADMISSION_ROUTES
from app.schemas.catalog import (
    ACADEMIC_YEAR_PATTERN,
    AdmissionConditionOut,
    FormationCreate,
    FormationDetail,
    FormationSummary,
    FormationUpdate,
    InstitutionOut,
    Page,
    ProgramCreate,
    ProgramDetail,
    ProgramSummary,
    ProgramUpdate,
    TuitionFeeOut,
)
from app.services import catalog as service
from app.services.catalog import CatalogConflict, CatalogForbidden, CatalogNotFound

router = APIRouter(prefix="/api/v1", tags=["catalog"])

DbSession = Annotated[Session, Depends(get_db)]
PageNumber = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]
AcademicYear = Annotated[str | None, Query(pattern=ACADEMIC_YEAR_PATTERN)]


def _raise(error: Exception, what: str) -> NoReturn:
    if isinstance(error, CatalogNotFound):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{what} introuvable.") from error
    if isinstance(error, CatalogForbidden):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Permission académique ou administration requise sur cet établissement.",
        ) from error
    if isinstance(error, CatalogConflict):
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"{what} existe déjà avec ce code ou cette année."
        ) from error
    raise error


# --- Lecture publique -------------------------------------------------------


@router.get("/institutions", response_model=list[InstitutionOut])
def list_institutions(db: DbSession) -> list:
    return service.list_institutions(db)


@router.get("/formations", response_model=Page[FormationSummary])
def list_formations(
    db: DbSession,
    institution: Annotated[str | None, Query(max_length=20, description="Code, ex. IIT")] = None,
    kind: Annotated[str | None, Query(max_length=50, description="licence, prepa, ingenieur…")] = None,
    q: Annotated[str | None, Query(max_length=100, description="Recherche nom/code")] = None,
    page: PageNumber = 1,
    size: PageSize = 20,
) -> Page[FormationSummary]:
    return service.list_formations(db, institution=institution, kind=kind, q=q, page=page, size=size)


@router.get("/formations/{formation_id}", response_model=FormationDetail)
def get_formation(formation_id: int, db: DbSession) -> FormationDetail:
    try:
        return service.get_formation(db, formation_id)
    except CatalogNotFound as exc:
        _raise(exc, "Formation")


@router.get("/formations/{formation_id}/tuition-fees", response_model=list[TuitionFeeOut])
def list_tuition_fees(
    formation_id: int, db: DbSession, academic_year: AcademicYear = None
) -> list[TuitionFeeOut]:
    try:
        return service.list_tuition_fees(db, formation_id, academic_year=academic_year)
    except CatalogNotFound as exc:
        _raise(exc, "Formation")


@router.get(
    "/formations/{formation_id}/admission-conditions",
    response_model=list[AdmissionConditionOut],
)
def list_admission_conditions(
    formation_id: int,
    db: DbSession,
    entry_year: Annotated[int | None, Query(ge=1, le=10)] = None,
    route: Annotated[str | None, Query(description=f"Une de : {', '.join(ADMISSION_ROUTES)}")] = None,
) -> list[AdmissionConditionOut]:
    if route is not None and route not in ADMISSION_ROUTES:
        raise HTTPException(422, "Voie d'admission inconnue.")
    try:
        return service.list_admission_conditions(
            db, formation_id, entry_year=entry_year, route=route
        )
    except CatalogNotFound as exc:
        _raise(exc, "Formation")


@router.get("/programs", response_model=Page[ProgramSummary])
def list_programs(
    db: DbSession,
    institution: Annotated[str | None, Query(max_length=20)] = None,
    formation_id: Annotated[int | None, Query(ge=1)] = None,
    specialty_id: Annotated[int | None, Query(ge=1)] = None,
    academic_year: AcademicYear = None,
    page: PageNumber = 1,
    size: PageSize = 20,
) -> Page[ProgramSummary]:
    return service.list_programs(
        db,
        institution=institution,
        formation_id=formation_id,
        specialty_id=specialty_id,
        academic_year=academic_year,
        page=page,
        size=size,
    )


@router.get("/programs/{program_id}", response_model=ProgramDetail)
def get_program(program_id: int, db: DbSession) -> ProgramDetail:
    try:
        return service.get_program(db, program_id)
    except CatalogNotFound as exc:
        _raise(exc, "Programme")


# --- Gestion (responsable académique / administration) ---------------------


@router.post("/formations", response_model=FormationDetail, status_code=status.HTTP_201_CREATED)
def create_formation(payload: FormationCreate, user: ResponsibleUser, db: DbSession) -> FormationDetail:
    try:
        return service.create_formation(db, user, payload)
    except (CatalogNotFound, CatalogForbidden, CatalogConflict) as exc:
        _raise(exc, "Établissement" if isinstance(exc, CatalogNotFound) else "Formation")


@router.patch("/formations/{formation_id}", response_model=FormationDetail)
def update_formation(
    formation_id: int, payload: FormationUpdate, user: ResponsibleUser, db: DbSession
) -> FormationDetail:
    try:
        return service.update_formation(db, user, formation_id, payload)
    except (CatalogNotFound, CatalogForbidden, CatalogConflict) as exc:
        _raise(exc, "Formation")


@router.post("/programs", response_model=ProgramDetail, status_code=status.HTTP_201_CREATED)
def create_program(payload: ProgramCreate, user: ResponsibleUser, db: DbSession) -> ProgramDetail:
    try:
        return service.create_program(db, user, payload)
    except (CatalogNotFound, CatalogForbidden, CatalogConflict) as exc:
        _raise(exc, "Spécialité" if isinstance(exc, CatalogNotFound) else "Programme")


@router.patch("/programs/{program_id}", response_model=ProgramDetail)
def update_program(
    program_id: int, payload: ProgramUpdate, user: ResponsibleUser, db: DbSession
) -> ProgramDetail:
    try:
        return service.update_program(db, user, program_id, payload)
    except (CatalogNotFound, CatalogForbidden, CatalogConflict) as exc:
        _raise(exc, "Programme")
