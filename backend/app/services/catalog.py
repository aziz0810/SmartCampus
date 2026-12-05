"""Catalog queries and management rules (SA-20, SA-21).

Reads are public (visitor, candidate, responsable). Writes need the
``academique`` or ``administration`` permission on the formation's
institution (IIT/ISB perimeter), checked here rather than by role alone.
"""

from __future__ import annotations

from sqlalchemy import Select, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.roles import effective_staff_permissions
from app.models.catalog import (
    AdmissionCondition,
    AdmissionConditionQualification,
    Formation,
    FormationPrerequisite,
    Institution,
    Program,
    ProgramSubject,
    Qualification,
    Specialty,
    Subject,
    TuitionFee,
)
from app.models.identity import AppUser
from app.schemas.catalog import (
    AdmissionConditionOut,
    FormationCreate,
    FormationDetail,
    FormationRef,
    FormationSummary,
    FormationUpdate,
    InstitutionRef,
    Page,
    PrerequisiteOut,
    ProgramCreate,
    ProgramDetail,
    ProgramSubjectOut,
    ProgramSummary,
    ProgramUpdate,
    QualificationOut,
    SpecialtyOut,
    SpecialtyRef,
    TuitionFeeOut,
)

CATALOG_EDIT_PERMISSIONS = frozenset({"academique", "administration"})


class CatalogNotFound(Exception):
    pass


class CatalogForbidden(Exception):
    pass


class CatalogConflict(Exception):
    pass


# --- helpers ----------------------------------------------------------------


def _paginate(db: Session, statement: Select, page: int, size: int) -> tuple[list, int]:
    total = db.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0
    rows = db.execute(statement.limit(size).offset((page - 1) * size)).all()
    return rows, total


def _formation_summary(formation: Formation, institution: Institution) -> FormationSummary:
    return FormationSummary(
        id=formation.id,
        code=formation.code,
        name=formation.name,
        kind=formation.kind,
        institution=InstitutionRef(code=institution.code, name=institution.name),
        is_demo=formation.is_demo,
    )


def _program_fields(
    program: Program, specialty: Specialty, formation: Formation, institution: Institution
) -> dict:
    return {
        "id": program.id,
        "academic_year": program.academic_year,
        "duration_semesters": program.duration_semesters,
        "specialty": SpecialtyRef(id=specialty.id, code=specialty.code, name=specialty.name),
        "formation": FormationRef(
            id=formation.id, code=formation.code, name=formation.name, kind=formation.kind
        ),
        "institution": InstitutionRef(code=institution.code, name=institution.name),
        "is_demo": program.is_demo,
    }


def _require_formation(db: Session, formation_id: int) -> tuple[Formation, Institution]:
    row = db.execute(
        select(Formation, Institution)
        .join(Institution, Institution.id == Formation.institution_id)
        .where(Formation.id == formation_id)
    ).first()
    if row is None:
        raise CatalogNotFound
    return row[0], row[1]


def _require_edit_right(db: Session, user: AppUser, institution_id: int) -> None:
    permissions = effective_staff_permissions(db, user, institution_id=institution_id)
    if not permissions & CATALOG_EDIT_PERMISSIONS:
        raise CatalogForbidden


def _commit_or_conflict(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise CatalogConflict from exc


# --- reads (public) ---------------------------------------------------------


def list_institutions(db: Session) -> list[Institution]:
    return list(db.scalars(select(Institution).order_by(Institution.code)))


def list_formations(
    db: Session,
    *,
    institution: str | None,
    kind: str | None,
    q: str | None,
    page: int,
    size: int,
) -> Page[FormationSummary]:
    statement = select(Formation, Institution).join(
        Institution, Institution.id == Formation.institution_id
    )
    if institution:
        statement = statement.where(func.lower(Institution.code) == institution.lower())
    if kind:
        statement = statement.where(func.lower(Formation.kind) == kind.lower())
    if q:
        pattern = f"%{q.strip()}%"
        statement = statement.where(
            or_(Formation.name.ilike(pattern), Formation.code.ilike(pattern))
        )
    statement = statement.order_by(Institution.code, Formation.name, Formation.id)
    rows, total = _paginate(db, statement, page, size)
    return Page(
        items=[_formation_summary(f, i) for f, i in rows], total=total, page=page, size=size
    )


def get_formation(db: Session, formation_id: int) -> FormationDetail:
    formation, institution = _require_formation(db, formation_id)
    specialties = db.scalars(
        select(Specialty).where(Specialty.formation_id == formation.id).order_by(Specialty.name)
    )
    prerequisites = db.scalars(
        select(FormationPrerequisite)
        .where(FormationPrerequisite.formation_id == formation.id)
        .order_by(FormationPrerequisite.id)
    )
    return FormationDetail(
        **_formation_summary(formation, institution).model_dump(),
        description=formation.description,
        source_note=formation.source_note,
        specialties=[SpecialtyOut.model_validate(s) for s in specialties],
        prerequisites=[PrerequisiteOut.model_validate(p) for p in prerequisites],
    )


def _program_query() -> Select:
    return (
        select(Program, Specialty, Formation, Institution)
        .join(Specialty, Specialty.id == Program.specialty_id)
        .join(Formation, Formation.id == Specialty.formation_id)
        .join(Institution, Institution.id == Formation.institution_id)
    )


def list_programs(
    db: Session,
    *,
    institution: str | None,
    formation_id: int | None,
    specialty_id: int | None,
    academic_year: str | None,
    page: int,
    size: int,
) -> Page[ProgramSummary]:
    statement = _program_query()
    if institution:
        statement = statement.where(func.lower(Institution.code) == institution.lower())
    if formation_id is not None:
        statement = statement.where(Formation.id == formation_id)
    if specialty_id is not None:
        statement = statement.where(Specialty.id == specialty_id)
    if academic_year:
        statement = statement.where(Program.academic_year == academic_year)
    statement = statement.order_by(
        Program.academic_year.desc(), Institution.code, Formation.name, Specialty.name, Program.id
    )
    rows, total = _paginate(db, statement, page, size)
    return Page(
        items=[ProgramSummary(**_program_fields(*row)) for row in rows],
        total=total,
        page=page,
        size=size,
    )


def get_program(db: Session, program_id: int) -> ProgramDetail:
    row = db.execute(_program_query().where(Program.id == program_id)).first()
    if row is None:
        raise CatalogNotFound
    program = row[0]
    subjects = db.execute(
        select(ProgramSubject, Subject)
        .join(Subject, Subject.id == ProgramSubject.subject_id)
        .where(ProgramSubject.program_id == program.id)
        .order_by(ProgramSubject.semester, Subject.name)
    ).all()
    return ProgramDetail(
        **_program_fields(*row),
        description=program.description,
        source_note=program.source_note,
        subjects=[
            ProgramSubjectOut(
                subject_id=subject.id,
                code=subject.code,
                name=subject.name,
                semester=link.semester,
                credits=link.credits,
                is_optional=link.is_optional,
            )
            for link, subject in subjects
        ],
    )


def list_tuition_fees(
    db: Session, formation_id: int, *, academic_year: str | None
) -> list[TuitionFeeOut]:
    _require_formation(db, formation_id)
    statement = select(TuitionFee).where(TuitionFee.formation_id == formation_id)
    if academic_year:
        statement = statement.where(TuitionFee.academic_year == academic_year)
    statement = statement.order_by(TuitionFee.academic_year.desc(), TuitionFee.fee_type)
    return [TuitionFeeOut.model_validate(fee) for fee in db.scalars(statement)]


def list_admission_conditions(
    db: Session,
    formation_id: int,
    *,
    entry_year: int | None,
    route: str | None,
) -> list[AdmissionConditionOut]:
    _require_formation(db, formation_id)
    statement = select(AdmissionCondition).where(AdmissionCondition.formation_id == formation_id)
    if entry_year is not None:
        statement = statement.where(AdmissionCondition.entry_year == entry_year)
    if route:
        statement = statement.where(AdmissionCondition.route == route)
    conditions = list(
        db.scalars(statement.order_by(AdmissionCondition.entry_year, AdmissionCondition.route))
    )

    accepted: dict[int, list[QualificationOut]] = {c.id: [] for c in conditions}
    if conditions:
        links = db.execute(
            select(AdmissionConditionQualification.admission_condition_id, Qualification)
            .join(Qualification, Qualification.id == AdmissionConditionQualification.qualification_id)
            .where(AdmissionConditionQualification.admission_condition_id.in_(accepted))
            .order_by(Qualification.name)
        ).all()
        for condition_id, qualification in links:
            accepted[condition_id].append(QualificationOut.model_validate(qualification))

    return [
        AdmissionConditionOut(
            id=c.id,
            specialty_id=c.specialty_id,
            entry_year=c.entry_year,
            route=c.route,
            min_average=c.min_average,
            selection_method=c.selection_method,
            academic_year=c.academic_year,
            description=c.description,
            accepted_qualifications=accepted[c.id],
            is_demo=c.is_demo,
            source_note=c.source_note,
        )
        for c in conditions
    ]


# --- management (responsable académique / administration) -----------------


def create_formation(db: Session, user: AppUser, data: FormationCreate) -> FormationDetail:
    institution = db.scalar(
        select(Institution).where(func.lower(Institution.code) == data.institution_code.lower())
    )
    if institution is None:
        raise CatalogNotFound
    _require_edit_right(db, user, institution.id)
    formation = Formation(
        institution_id=institution.id,
        code=data.code.strip(),
        name=data.name.strip(),
        kind=data.kind.strip(),
        description=data.description,
        source_note=data.source_note,
    )
    db.add(formation)
    _commit_or_conflict(db)
    return get_formation(db, formation.id)


def update_formation(
    db: Session, user: AppUser, formation_id: int, data: FormationUpdate
) -> FormationDetail:
    formation, institution = _require_formation(db, formation_id)
    _require_edit_right(db, user, institution.id)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(formation, field, value.strip() if field in {"name", "kind"} else value)
    _commit_or_conflict(db)
    return get_formation(db, formation.id)


def create_program(db: Session, user: AppUser, data: ProgramCreate) -> ProgramDetail:
    row = db.execute(
        select(Specialty, Formation)
        .join(Formation, Formation.id == Specialty.formation_id)
        .where(Specialty.id == data.specialty_id)
    ).first()
    if row is None:
        raise CatalogNotFound
    _require_edit_right(db, user, row[1].institution_id)
    program = Program(
        specialty_id=data.specialty_id,
        academic_year=data.academic_year,
        duration_semesters=data.duration_semesters,
        description=data.description,
        source_note=data.source_note,
    )
    db.add(program)
    _commit_or_conflict(db)
    return get_program(db, program.id)


def update_program(
    db: Session, user: AppUser, program_id: int, data: ProgramUpdate
) -> ProgramDetail:
    row = db.execute(_program_query().where(Program.id == program_id)).first()
    if row is None:
        raise CatalogNotFound
    program, institution = row[0], row[3]
    _require_edit_right(db, user, institution.id)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(program, field, value)
    _commit_or_conflict(db)
    return get_program(db, program.id)
