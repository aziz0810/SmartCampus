"""Test data and login helpers for the request workflow tests."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select

from app.auth.password import hash_password
from app.models.applications import StaffPermission
from app.models.catalog import Formation, Institution, Program, ProgramSubject, Specialty, Subject
from app.models.identity import AppUser, Role

PASSWORD = "RequestsTestPass123!"


@dataclass
class World:
    iit: Institution
    isb: Institution
    licence: Formation
    ingenieur: Formation
    isb_formation: Formation
    gl: Specialty
    program: Program
    other_program: Program


def _role(db, code: str) -> Role:
    role = db.scalar(select(Role).where(Role.code == code))
    if role is None:
        role = Role(code=code, name=code.title())
        db.add(role)
        db.flush()
    return role


def seed_world(db) -> World:
    iit = Institution(code="IIT-R", name="IIT Test")
    isb = Institution(code="ISB-R", name="ISB Test")
    db.add_all([iit, isb])
    db.flush()
    licence = Formation(institution_id=iit.id, code="LIC-R", name="Licence Info", kind="licence")
    ingenieur = Formation(institution_id=iit.id, code="ING-R", name="Ingénieur Info", kind="ingenieur")
    isb_formation = Formation(institution_id=isb.id, code="MGT-R", name="Management", kind="licence")
    db.add_all([licence, ingenieur, isb_formation])
    db.flush()
    gl = Specialty(formation_id=licence.id, code="GL-R", name="Génie logiciel")
    ing_spec = Specialty(formation_id=ingenieur.id, code="GI-R", name="Génie informatique")
    db.add_all([gl, ing_spec])
    db.flush()
    program = Program(specialty_id=gl.id, academic_year="2026-2027", duration_semesters=6)
    other_program = Program(specialty_id=ing_spec.id, academic_year="2026-2027", duration_semesters=6)
    db.add_all([program, other_program])
    db.flush()

    # Semesters 1-4 matter for an entry in year 3; semester 5 must be ignored.
    subjects = [
        ("ALGO-R", "Algorithmique et structures de données", 1, "6.0", False),
        ("MATH-R", "Analyse mathématique 1", 1, "4.0", False),
        ("BDD-R", "Bases de données relationnelles", 3, "5.0", False),
        ("RES-R", "Réseaux informatiques", 4, "5.0", False),
        ("OPT-R", "Option photographie", 2, "2.0", True),
        ("PFE-R", "Projet de fin d'études", 5, "10.0", False),
    ]
    for code, name, semester, credits, optional in subjects:
        subject = Subject(code=code, name=name)
        db.add(subject)
        db.flush()
        db.add(ProgramSubject(program_id=program.id, subject_id=subject.id, semester=semester,
                              credits=Decimal(credits), is_optional=optional))
    db.flush()
    return World(iit, isb, licence, ingenieur, isb_formation, gl, program, other_program)


def make_candidate(db, email: str) -> AppUser:
    user = AppUser(email=email, full_name="Candidat Test", password_hash=hash_password(PASSWORD),
                   role_id=_role(db, "candidat").id)
    db.add(user)
    db.flush()
    return user


def make_staff(db, email: str, institution: Institution, permissions: list[str]) -> AppUser:
    user = AppUser(email=email, full_name="Responsable Test", password_hash=hash_password(PASSWORD),
                   role_id=_role(db, "responsable").id, institution_id=institution.id)
    db.add(user)
    db.flush()
    for permission in permissions:
        db.add(StaffPermission(user_id=user.id, permission=permission, institution_id=institution.id))
    db.flush()
    return user


def login(client, email: str) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}
