"""SA-22: reliability of the catalog APIs (SA-20 formations/programmes, SA-21 fees/admission)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select

from app.auth.password import hash_password
from app.models.applications import StaffPermission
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
from app.models.identity import AppUser, Role

PASSWORD = "CatalogStaffPass123!"


@dataclass
class Catalog:
    iit: Institution
    isb: Institution
    licence: Formation
    prepa: Formation
    management: Formation
    gl: Specialty
    program: Program


def _seed(db) -> Catalog:
    iit = Institution(code="IIT-T", name="Institut Test")
    isb = Institution(code="ISB-T", name="Business Test")
    db.add_all([iit, isb])
    db.flush()

    licence = Formation(
        institution_id=iit.id, code="LIC-T", name="Licence Informatique Test", kind="licence",
        description="Licence fictive", is_demo=True, source_note="Donnée de démonstration",
    )
    prepa = Formation(institution_id=iit.id, code="PREPA-T", name="Prépa Intégrée Test", kind="prepa")
    management = Formation(institution_id=isb.id, code="MGT-T", name="Licence Management Test", kind="licence")
    db.add_all([licence, prepa, management])
    db.flush()

    gl = Specialty(formation_id=licence.id, code="GL", name="Génie logiciel")
    db.add(gl)
    db.flush()
    program = Program(specialty_id=gl.id, academic_year="2026-2027", duration_semesters=6)
    db.add(program)
    db.flush()

    algo = Subject(code="ALGO-T", name="Algorithmique")
    web = Subject(code="WEB-T", name="Développement web")
    db.add_all([algo, web])
    db.flush()
    db.add_all([
        ProgramSubject(program_id=program.id, subject_id=web.id, semester=3, credits=Decimal("4.0"), is_optional=True),
        ProgramSubject(program_id=program.id, subject_id=algo.id, semester=1, credits=Decimal("5.5")),
        TuitionFee(formation_id=licence.id, academic_year="2026-2027", fee_type="tuition", amount=Decimal("6500.00")),
        TuitionFee(formation_id=licence.id, academic_year="2025-2026", fee_type="tuition", amount=Decimal("6200.00")),
        FormationPrerequisite(formation_id=licence.id, description="Bases en mathématiques"),
    ])
    bac = Qualification(code="BAC-INFO-T", name="Bac Sciences de l'informatique", kind="bac")
    db.add(bac)
    condition = AdmissionCondition(
        formation_id=licence.id, entry_year=1, route="bac", min_average=Decimal("12.00"),
        selection_method="Étude de dossier", academic_year="2026-2027", description="Entrée en L1",
    )
    db.add(condition)
    db.flush()
    db.add(AdmissionConditionQualification(admission_condition_id=condition.id, qualification_id=bac.id))
    db.flush()
    return Catalog(iit, isb, licence, prepa, management, gl, program)


def _staff(db, email: str, institution: Institution, permissions: list[str]) -> None:
    role = db.scalar(select(Role).where(Role.code == "responsable"))
    if role is None:
        role = Role(code="responsable", name="Responsable")
        db.add(role)
        db.flush()
    user = AppUser(
        email=email, full_name="Staff Test", password_hash=hash_password(PASSWORD),
        role_id=role.id, institution_id=institution.id,
    )
    db.add(user)
    db.flush()
    for permission in permissions:
        db.add(StaffPermission(user_id=user.id, permission=permission, institution_id=institution.id))
    db.flush()


def _auth(client, email: str) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


# --- SA-20: lecture publique -------------------------------------------------


def test_catalog_reads_are_public(client, db_session):
    _seed(db_session)
    for path in ("/api/v1/institutions", "/api/v1/formations", "/api/v1/programs"):
        assert client.get(path).status_code == 200, path


def test_formations_are_filtered_searched_and_paginated(client, db_session):
    c = _seed(db_session)

    iit = client.get("/api/v1/formations", params={"institution": "iit-t"}).json()
    assert iit["total"] == 2
    assert {f["code"] for f in iit["items"]} == {"LIC-T", "PREPA-T"}

    licences = client.get("/api/v1/formations", params={"kind": "LICENCE", "q": "test"}).json()
    assert {f["code"] for f in licences["items"]} == {"LIC-T", "MGT-T"}
    assert {f["institution"]["code"] for f in licences["items"]} == {"IIT-T", "ISB-T"}

    page = client.get("/api/v1/formations", params={"q": "-T", "size": 2, "page": 2}).json()
    assert page["page"] == 2 and page["size"] == 2 and page["total"] == 3
    assert len(page["items"]) == 1

    assert client.get("/api/v1/formations", params={"size": 101}).status_code == 422
    assert client.get("/api/v1/formations", params={"page": 0}).status_code == 422


def test_formation_detail_exposes_specialties_prerequisites_and_demo_flag(client, db_session):
    c = _seed(db_session)
    detail = client.get(f"/api/v1/formations/{c.licence.id}").json()
    assert detail["is_demo"] is True
    assert detail["source_note"] == "Donnée de démonstration"
    assert [s["code"] for s in detail["specialties"]] == ["GL"]
    assert detail["prerequisites"][0]["description"] == "Bases en mathématiques"
    assert client.get("/api/v1/formations/999999").status_code == 404


def test_program_list_and_detail_with_subjects_by_semester(client, db_session):
    c = _seed(db_session)
    listed = client.get("/api/v1/programs", params={"formation_id": c.licence.id}).json()
    assert listed["total"] == 1
    item = listed["items"][0]
    assert item["formation"]["code"] == "LIC-T" and item["institution"]["code"] == "IIT-T"

    assert client.get("/api/v1/programs", params={"academic_year": "2030-2031"}).json()["total"] == 0
    assert client.get("/api/v1/programs", params={"academic_year": "2026"}).status_code == 422

    detail = client.get(f"/api/v1/programs/{c.program.id}").json()
    assert [(s["code"], s["semester"]) for s in detail["subjects"]] == [("ALGO-T", 1), ("WEB-T", 3)]
    assert detail["subjects"][1]["is_optional"] is True
    assert Decimal(detail["subjects"][0]["credits"]) == Decimal("5.5")
    assert client.get("/api/v1/programs/999999").status_code == 404


# --- SA-21: tarifs et conditions d'admission ---------------------------------


def test_tuition_fees_by_formation_and_year(client, db_session):
    c = _seed(db_session)
    fees = client.get(f"/api/v1/formations/{c.licence.id}/tuition-fees").json()
    assert [f["academic_year"] for f in fees] == ["2026-2027", "2025-2026"]
    assert fees[0]["currency"] == "TND" and Decimal(fees[0]["amount"]) == Decimal("6500.00")

    filtered = client.get(
        f"/api/v1/formations/{c.licence.id}/tuition-fees", params={"academic_year": "2025-2026"}
    ).json()
    assert len(filtered) == 1
    assert client.get(f"/api/v1/formations/{c.prepa.id}/tuition-fees").json() == []
    assert client.get("/api/v1/formations/999999/tuition-fees").status_code == 404


def test_admission_conditions_include_accepted_qualifications(client, db_session):
    c = _seed(db_session)
    conditions = client.get(f"/api/v1/formations/{c.licence.id}/admission-conditions").json()
    assert len(conditions) == 1
    condition = conditions[0]
    assert condition["route"] == "bac" and Decimal(condition["min_average"]) == Decimal("12.00")
    assert [q["code"] for q in condition["accepted_qualifications"]] == ["BAC-INFO-T"]

    url = f"/api/v1/formations/{c.licence.id}/admission-conditions"
    assert client.get(url, params={"route": "prepa"}).json() == []
    assert client.get(url, params={"route": "inconnue"}).status_code == 422
    assert client.get("/api/v1/formations/999999/admission-conditions").status_code == 404


# --- SA-20: gestion par les responsables ---------------------------------------


def test_catalog_writes_require_authentication(client, db_session):
    _seed(db_session)
    body = {"institution_code": "IIT-T", "code": "NEW", "name": "Nouvelle", "kind": "licence"}
    assert client.post("/api/v1/formations", json=body).status_code == 401


def test_academic_staff_manage_their_own_institution_only(client, db_session):
    c = _seed(db_session)
    _staff(db_session, "academique.iit@example.com", c.iit, ["academique"])
    headers = _auth(client, "academique.iit@example.com")

    created = client.post(
        "/api/v1/formations",
        headers=headers,
        json={"institution_code": "IIT-T", "code": "ING-T", "name": " Ingénieur Test ", "kind": "ingenieur"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["name"] == "Ingénieur Test"
    assert created.json()["is_demo"] is False

    duplicate = client.post(
        "/api/v1/formations",
        headers=headers,
        json={"institution_code": "IIT-T", "code": "ING-T", "name": "Doublon", "kind": "ingenieur"},
    )
    assert duplicate.status_code == 409

    other_institution = client.post(
        "/api/v1/formations",
        headers=headers,
        json={"institution_code": "ISB-T", "code": "X", "name": "Hors périmètre", "kind": "licence"},
    )
    assert other_institution.status_code == 403
    assert client.patch(
        f"/api/v1/formations/{c.management.id}", headers=headers, json={"name": "Piratée"}
    ).status_code == 403

    updated = client.patch(
        f"/api/v1/formations/{c.prepa.id}", headers=headers, json={"description": "Deux ans"}
    )
    assert updated.status_code == 200 and updated.json()["description"] == "Deux ans"
    assert client.patch(
        f"/api/v1/formations/{c.prepa.id}", headers=headers, json={"name": None}
    ).status_code == 422


def test_programs_are_created_and_updated_with_validation(client, db_session):
    c = _seed(db_session)
    _staff(db_session, "admin.iit@example.com", c.iit, ["administration"])
    headers = _auth(client, "admin.iit@example.com")

    created = client.post(
        "/api/v1/programs",
        headers=headers,
        json={"specialty_id": c.gl.id, "academic_year": "2027-2028", "duration_semesters": 6},
    )
    assert created.status_code == 201, created.text
    assert created.json()["specialty"]["code"] == "GL"

    same_year = client.post(
        "/api/v1/programs",
        headers=headers,
        json={"specialty_id": c.gl.id, "academic_year": "2027-2028", "duration_semesters": 6},
    )
    assert same_year.status_code == 409
    assert client.post(
        "/api/v1/programs",
        headers=headers,
        json={"specialty_id": c.gl.id, "academic_year": "27-28", "duration_semesters": 6},
    ).status_code == 422
    assert client.post(
        "/api/v1/programs",
        headers=headers,
        json={"specialty_id": 999999, "academic_year": "2027-2028", "duration_semesters": 6},
    ).status_code == 404

    patched = client.patch(
        f"/api/v1/programs/{c.program.id}", headers=headers, json={"duration_semesters": 4}
    )
    assert patched.status_code == 200 and patched.json()["duration_semesters"] == 4


def test_staff_without_catalog_permission_is_refused(client, db_session):
    c = _seed(db_session)
    _staff(db_session, "entretien.iit@example.com", c.iit, ["entretien"])
    headers = _auth(client, "entretien.iit@example.com")
    response = client.patch(
        f"/api/v1/programs/{c.program.id}", headers=headers, json={"duration_semesters": 2}
    )
    assert response.status_code == 403
