"""Equivalence requests (SA-70), subject comparison (SA-71) and report /
human decision preparation (SA-72).

Life cycle (model SA-13): BROUILLON → SOUMISE → EN_VERIFICATION (⇄ INCOMPLETE)
→ EN_EVALUATION → ACCEPTEE / PARTIELLE / REFUSEE.

The comparison is deterministic and explainable on purpose: every target
subject gets a status and the reasons behind it, so a responsable can check
it. It only *suggests* a decision; the decision itself is a separate staff
action that requires a reason and an existing analysis.
"""

from __future__ import annotations

import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from difflib import SequenceMatcher

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.applications import EQUIVALENCE_DECIDED, EquivalenceRequest
from app.models.catalog import Formation, Institution, Program, ProgramSubject, Qualification, Specialty, Subject
from app.models.equivalence import EquivalenceAnalysis, EquivalenceCourse
from app.models.identity import AppUser
from app.schemas.catalog import Page
from app.schemas.requests import (
    AnalysisOut,
    EquivalenceCourseIn,
    EquivalenceCourseOut,
    EquivalenceCreate,
    EquivalenceOut,
    HistoryEntryOut,
    SubjectMatchOut,
    TransitionRequest,
)
from app.services.request_common import (
    READ_PERMISSIONS,
    RequestConflict,
    RequestForbidden,
    RequestInvalid,
    RequestNotFound,
    ensure_can_read,
    history_for,
    is_candidate,
    now,
    paginate,
    record_history,
    require_staff,
    staff_institution_ids,
)

EQUIVALENCE_PERMISSIONS = frozenset({"academique", "administration"})
EDITABLE = frozenset({"BROUILLON", "INCOMPLETE"})

STAFF_TRANSITIONS: dict[str, frozenset[str]] = {
    "SOUMISE": frozenset({"EN_VERIFICATION"}),
    "EN_VERIFICATION": frozenset({"INCOMPLETE", "EN_EVALUATION"}),
    "INCOMPLETE": frozenset({"EN_VERIFICATION"}),
    "EN_EVALUATION": frozenset(EQUIVALENCE_DECIDED),
}

# --- SA-71 thresholds (documented in the report) ----------------------------
SIMILARITY_THRESHOLD = 0.6
PASSING_GRADE = Decimal("10")
CREDIT_RATIO = Decimal("0.75")
ACCEPT_COVERAGE = Decimal("0.85")
PARTIAL_COVERAGE = Decimal("0.40")

_STOPWORDS = frozenset(
    "a au aux d de des du en et l la le les pour sur un une of the and to in".split()
)


# --- loading / output ---------------------------------------------------------


def _load(db: Session, request_id: int) -> tuple[EquivalenceRequest, Formation, Institution]:
    row = db.execute(
        select(EquivalenceRequest, Formation, Institution)
        .join(Formation, Formation.id == EquivalenceRequest.target_formation_id)
        .join(Institution, Institution.id == Formation.institution_id)
        .where(EquivalenceRequest.id == request_id)
    ).first()
    if row is None:
        raise RequestNotFound
    return row[0], row[1], row[2]


def _courses(db: Session, request_id: int) -> list[EquivalenceCourse]:
    return list(
        db.scalars(
            select(EquivalenceCourse)
            .where(EquivalenceCourse.equivalence_request_id == request_id)
            .order_by(EquivalenceCourse.id)
        )
    )


def _out(db: Session, item: EquivalenceRequest, formation: Formation, institution: Institution,
         *, full: bool = True) -> EquivalenceOut:
    return EquivalenceOut(
        id=item.id,
        candidate_id=item.candidate_id,
        target_formation_id=formation.id,
        target_formation_name=formation.name,
        institution_code=institution.code,
        target_entry_year=item.target_entry_year,
        qualification_id=item.qualification_id,
        previous_institution=item.previous_institution,
        status=item.status,
        consent_at=item.consent_at,
        submitted_at=item.submitted_at,
        decided_at=item.decided_at,
        decided_by_id=item.decided_by_id,
        decision_reason=item.decision_reason,
        created_at=item.created_at,
        courses=[EquivalenceCourseOut.model_validate(c) for c in _courses(db, item.id)] if full else [],
        history=[HistoryEntryOut.model_validate(h)
                 for h in history_for(db, equivalence_request_id=item.id)] if full else [],
    )


def _add_courses(db: Session, request_id: int, courses: list[EquivalenceCourseIn]) -> None:
    for course in courses:
        db.add(EquivalenceCourse(equivalence_request_id=request_id, **course.model_dump()))


# --- SA-70: dossier -------------------------------------------------------------


def create(db: Session, candidate: AppUser, data: EquivalenceCreate) -> EquivalenceOut:
    if db.get(Formation, data.target_formation_id) is None:
        raise RequestNotFound
    if data.qualification_id is not None and db.get(Qualification, data.qualification_id) is None:
        raise RequestInvalid("Diplôme inconnu.")
    item = EquivalenceRequest(
        candidate_id=candidate.id,
        target_formation_id=data.target_formation_id,
        target_entry_year=data.target_entry_year,
        qualification_id=data.qualification_id,
        previous_institution=data.previous_institution,
        status="BROUILLON",
    )
    db.add(item)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise RequestConflict("Une demande d'équivalence active existe déjà pour cette formation.") from exc
    _add_courses(db, item.id, data.courses)
    record_history(db, from_status=None, to_status="BROUILLON", actor=candidate,
                   equivalence_request_id=item.id)
    db.commit()
    return get(db, candidate, item.id)


def get(db: Session, user: AppUser, request_id: int) -> EquivalenceOut:
    item, formation, institution = _load(db, request_id)
    ensure_can_read(db, user, candidate_id=item.candidate_id, institution_id=institution.id)
    return _out(db, item, formation, institution)


def list_for(db: Session, user: AppUser, *, status: str | None, page: int, size: int) -> Page[EquivalenceOut]:
    statement = (
        select(EquivalenceRequest)
        .join(Formation, Formation.id == EquivalenceRequest.target_formation_id)
        .order_by(EquivalenceRequest.created_at.desc(), EquivalenceRequest.id.desc())
    )
    if is_candidate(user):
        statement = statement.where(EquivalenceRequest.candidate_id == user.id)
    else:
        institutions = staff_institution_ids(db, user, READ_PERMISSIONS)
        if not institutions:
            raise RequestForbidden
        statement = statement.where(Formation.institution_id.in_(institutions))
    if status:
        statement = statement.where(EquivalenceRequest.status == status)
    rows, total = paginate(db, statement, page, size)
    return Page(items=[_out(db, *_load(db, r.id), full=False) for r in rows],
                total=total, page=page, size=size)


def _own_for_update(db: Session, candidate: AppUser, request_id: int) -> EquivalenceRequest:
    item = db.scalar(
        select(EquivalenceRequest).where(EquivalenceRequest.id == request_id).with_for_update()
    )
    if item is None or item.candidate_id != candidate.id:
        raise RequestNotFound
    return item


def replace_courses(db: Session, candidate: AppUser, request_id: int,
                    courses: list[EquivalenceCourseIn]) -> EquivalenceOut:
    item = _own_for_update(db, candidate, request_id)
    if item.status not in EDITABLE:
        raise RequestConflict("Les cours ne sont modifiables qu'en brouillon ou si le dossier est incomplet.")
    db.execute(delete(EquivalenceCourse).where(EquivalenceCourse.equivalence_request_id == item.id))
    _add_courses(db, item.id, courses)
    db.commit()
    return get(db, candidate, item.id)


def submit(db: Session, candidate: AppUser, request_id: int) -> EquivalenceOut:
    """First submission (BROUILLON → SOUMISE) or resubmission of an
    incomplete file (INCOMPLETE → EN_VERIFICATION)."""
    item = _own_for_update(db, candidate, request_id)
    if item.status not in EDITABLE:
        raise RequestConflict("Ce dossier ne peut pas être soumis dans son état actuel.")
    if not _courses(db, item.id):
        raise RequestInvalid("Déclarez au moins un cours suivi avant de soumettre.")
    previous = item.status
    if previous == "BROUILLON":
        moment = now()
        item.consent_at = moment
        item.submitted_at = moment
        item.status = "SOUMISE"
    else:
        item.status = "EN_VERIFICATION"
    record_history(db, from_status=previous, to_status=item.status, actor=candidate,
                   reason="Soumission avec consentement", equivalence_request_id=item.id)
    db.commit()
    return get(db, candidate, item.id)


# --- SA-71: comparaison des matières -------------------------------------------


def normalize(text: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return [token for token in re.split(r"[^a-z0-9]+", plain) if token and token not in _STOPWORDS]


def similarity(a: str, b: str) -> float:
    """Title similarity in [0, 1]: best of shared-word ratio and character similarity."""
    ta, tb = normalize(a), normalize(b)
    if not ta or not tb:
        return 0.0
    jaccard = len(set(ta) & set(tb)) / len(set(ta) | set(tb))
    sequence = SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio()
    return round(max(jaccard, sequence), 3)


def _considered_subjects(db: Session, program: Program, entry_year: int) -> list[tuple[ProgramSubject, Subject]]:
    last_semester = 2 * (entry_year - 1)
    return list(
        db.execute(
            select(ProgramSubject, Subject)
            .join(Subject, Subject.id == ProgramSubject.subject_id)
            .where(ProgramSubject.program_id == program.id,
                   ProgramSubject.semester <= last_semester,
                   ProgramSubject.is_optional.is_(False))
            .order_by(ProgramSubject.semester, Subject.name)
        ).all()
    )


def compare(subjects: list[tuple[ProgramSubject, Subject]],
            courses: list[EquivalenceCourse]) -> list[SubjectMatchOut]:
    """One-to-one matching, best title similarity first."""
    pairs = sorted(
        ((similarity(subject.name, course.name), si, ci)
         for si, (_, subject) in enumerate(subjects)
         for ci, course in enumerate(courses)),
        key=lambda pair: pair[0],
        reverse=True,
    )
    chosen: dict[int, tuple[float, int]] = {}
    used_courses: set[int] = set()
    for score, si, ci in pairs:
        if score < SIMILARITY_THRESHOLD:
            break
        if si in chosen or ci in used_courses:
            continue
        chosen[si] = (score, ci)
        used_courses.add(ci)

    results: list[SubjectMatchOut] = []
    for si, (link, subject) in enumerate(subjects):
        base = dict(subject_id=subject.id, subject_code=subject.code, subject_name=subject.name,
                    semester=link.semester, credits=link.credits)
        if si not in chosen:
            results.append(SubjectMatchOut(**base, status="non_couvert",
                                           reasons=["Aucun cours déclaré ne correspond à cet intitulé."]))
            continue
        score, ci = chosen[si]
        course = courses[ci]
        reasons = [f"Intitulé proche de « {course.name} » (similarité {score:.2f})."]
        partial = False
        if course.grade is None:
            partial = True
            reasons.append("Note non renseignée.")
        elif course.grade < PASSING_GRADE:
            partial = True
            reasons.append(f"Note {course.grade}/20 inférieure à {PASSING_GRADE}/20.")
        if course.credits is not None and link.credits and course.credits < CREDIT_RATIO * link.credits:
            partial = True
            reasons.append(f"Crédits insuffisants ({course.credits} pour {link.credits} attendus).")
        results.append(SubjectMatchOut(**base, status="partiel" if partial else "valide",
                                       matched_course=course.name, similarity=score, reasons=reasons))
    return results


def _suggest(coverage: Decimal) -> str:
    if coverage >= ACCEPT_COVERAGE:
        return "ACCEPTEE"
    if coverage >= PARTIAL_COVERAGE:
        return "PARTIELLE"
    return "REFUSEE"


# --- SA-72: rapport et préparation de la décision -------------------------------


def _summary(program: Program, entry_year: int, details: list[SubjectMatchOut],
             required: Decimal, validated: Decimal, coverage: Decimal, suggestion: str) -> str:
    counts = {status: sum(1 for d in details if d.status == status)
              for status in ("valide", "partiel", "non_couvert")}
    lines = [
        f"Pré-analyse automatique pour une entrée en année {entry_year} "
        f"(programme {program.academic_year}, semestres 1 à {2 * (entry_year - 1)}).",
        f"Couverture : {coverage * 100:.0f} % des crédits ({validated} / {required}).",
        f"Matières : {counts['valide']} validée(s), {counts['partiel']} partielle(s), "
        f"{counts['non_couvert']} non couverte(s).",
    ]
    to_check = [d.subject_name for d in details if d.status != "valide"]
    if to_check:
        lines.append("Points à vérifier : " + ", ".join(to_check) + ".")
    lines.append(
        f"Proposition : {suggestion}. Cette proposition n'est pas une décision : "
        "un responsable académique doit la confirmer ou l'ajuster, avec un motif."
    )
    return "\n".join(lines)


def _analysis_out(analysis: EquivalenceAnalysis) -> AnalysisOut:
    return AnalysisOut(
        equivalence_request_id=analysis.equivalence_request_id,
        program_id=analysis.program_id,
        coverage=analysis.coverage,
        required_credits=analysis.required_credits,
        validated_credits=analysis.validated_credits,
        suggested_decision=analysis.suggested_decision,
        summary=analysis.summary,
        details=[SubjectMatchOut.model_validate(d) for d in analysis.details],
        generated_at=analysis.generated_at,
    )


def _can_act(db: Session, user: AppUser, item: EquivalenceRequest, institution: Institution) -> None:
    if is_candidate(user):
        if item.candidate_id != user.id:
            raise RequestNotFound
        return
    require_staff(db, user, institution.id, EQUIVALENCE_PERMISSIONS)


def analyze(db: Session, user: AppUser, request_id: int, program_id: int) -> AnalysisOut:
    """Run (or re-run) the comparison. Candidates get a pre-analysis of their
    own file; responsables run it on files of their institution."""
    item, formation, institution = _load(db, request_id)
    _can_act(db, user, item, institution)
    if item.status in EQUIVALENCE_DECIDED:
        raise RequestConflict("La demande est déjà décidée.")
    row = db.execute(
        select(Program, Specialty).join(Specialty, Specialty.id == Program.specialty_id)
        .where(Program.id == program_id)
    ).first()
    if row is None:
        raise RequestNotFound
    program, specialty = row
    if specialty.formation_id != formation.id:
        raise RequestInvalid("Ce programme n'appartient pas à la formation visée.")
    entry_year = item.target_entry_year or 1
    if entry_year < 2:
        raise RequestInvalid("Entrée en 1re année : aucune matière à faire valider.")

    subjects = _considered_subjects(db, program, entry_year)
    if not subjects:
        raise RequestInvalid("Le programme ne contient aucune matière pour ces semestres.")
    details = compare(subjects, _courses(db, item.id))

    required = sum((link.credits for link, _ in subjects), Decimal("0"))
    validated = sum((d.credits for d in details if d.status == "valide"), Decimal("0"))
    coverage = (validated / required).quantize(Decimal("0.001"), ROUND_HALF_UP) if required else Decimal("0")
    suggestion = _suggest(coverage)

    db.execute(delete(EquivalenceAnalysis).where(EquivalenceAnalysis.equivalence_request_id == item.id))
    analysis = EquivalenceAnalysis(
        equivalence_request_id=item.id,
        program_id=program.id,
        coverage=coverage,
        required_credits=required,
        validated_credits=validated,
        suggested_decision=suggestion,
        summary=_summary(program, entry_year, details, required, validated, coverage, suggestion),
        details=[d.model_dump(mode="json") for d in details],
        generated_by_id=user.id,
    )
    db.add(analysis)
    db.commit()
    db.refresh(analysis)
    return _analysis_out(analysis)


def get_analysis(db: Session, user: AppUser, request_id: int) -> AnalysisOut:
    item, _, institution = _load(db, request_id)
    ensure_can_read(db, user, candidate_id=item.candidate_id, institution_id=institution.id)
    analysis = db.scalar(select(EquivalenceAnalysis).where(EquivalenceAnalysis.equivalence_request_id == item.id))
    if analysis is None:
        raise RequestNotFound
    return _analysis_out(analysis)


def transition(db: Session, staff: AppUser, request_id: int, data: TransitionRequest) -> EquivalenceOut:
    item, formation, institution = _load(db, request_id)
    require_staff(db, staff, institution.id, EQUIVALENCE_PERMISSIONS)
    if data.to_status not in STAFF_TRANSITIONS.get(item.status, frozenset()):
        raise RequestConflict(f"Passage {item.status} → {data.to_status} impossible.")
    if data.to_status in EQUIVALENCE_DECIDED:
        if not data.reason:
            raise RequestInvalid("La décision doit être motivée.")
        has_analysis = db.scalar(
            select(EquivalenceAnalysis.id).where(EquivalenceAnalysis.equivalence_request_id == item.id)
        )
        if has_analysis is None:
            raise RequestConflict("Lancez d'abord l'analyse des matières avant de décider.")
        item.decided_at = now()
        item.decided_by_id = staff.id
        item.decision_reason = data.reason
    if data.to_status == "INCOMPLETE" and not data.reason:
        raise RequestInvalid("Précisez ce qui manque au dossier.")

    previous = item.status
    item.status = data.to_status
    record_history(db, from_status=previous, to_status=data.to_status, actor=staff,
                   reason=data.reason, equivalence_request_id=item.id)
    db.commit()
    return _out(db, item, formation, institution)
