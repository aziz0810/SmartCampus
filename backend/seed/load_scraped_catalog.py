"""Idempotently load source-backed rows from the IIT scraper output."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.models import (
    Formation,
    Institution,
    Program,
    ProgramSubject,
    Specialty,
    Subject,
    TuitionFee,
)


DEFAULT_SOURCE = Path(__file__).with_name("iit_scraped_catalog.json")
ACADEMIC_YEAR = re.compile(r"^\d{4}-\d{4}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _required_text(row: dict[str, Any], field: str, location: str, maximum: int) -> str:
    value = row.get(field)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise ValueError(f"{location}.{field} must be a non-empty string up to {maximum} characters")
    return value.strip()


def _validate_provenance(row: dict[str, Any], location: str) -> None:
    provenance = row.get("provenance")
    if not isinstance(provenance, dict):
        raise ValueError(f"{location}.provenance is required for source-backed data")
    source_url = provenance.get("source_url")
    consulted_on = provenance.get("consulted_on")
    content_hash = provenance.get("content_hash")
    if not isinstance(source_url, str) or not source_url.startswith("https://iit.tn/"):
        raise ValueError(f"{location}.provenance.source_url must point to https://iit.tn/")
    if not isinstance(consulted_on, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", consulted_on):
        raise ValueError(f"{location}.provenance.consulted_on must use YYYY-MM-DD format")
    if content_hash is not None and (not isinstance(content_hash, str) or not SHA256.fullmatch(content_hash)):
        raise ValueError(f"{location}.provenance.content_hash must be a SHA-256 hex digest")
    if provenance.get("needs_review", row.get("needs_review")) is not True:
        raise ValueError(f"{location} must remain marked as needing human review")


def _validate_source(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("scraped catalog root must be a JSON object")
    for key in ("institutions", "formations", "subjects", "programs", "tuition_fees"):
        if not isinstance(data.get(key), list):
            raise ValueError(f"scraped catalog must contain a {key} list")

    institutions: dict[str, dict[str, Any]] = {}
    for index, row in enumerate(data["institutions"]):
        where = f"institutions[{index}]"
        if not isinstance(row, dict):
            raise ValueError(f"{where} must be an object")
        code = _required_text(row, "code", where, 20)
        if code.casefold() in institutions:
            raise ValueError(f"duplicate institution code {code!r}")
        if row.get("is_demo") is not False:
            raise ValueError(f"{where} is not marked as source-backed data")
        _validate_provenance(row, where)
        _required_text(row, "name", where, 255)
        website_url = row.get("website_url")
        if website_url is not None and (not isinstance(website_url, str) or len(website_url) > 500):
            raise ValueError(f"{where}.website_url must be null or at most 500 characters")
        institutions[code.casefold()] = row

    formation_codes: set[str] = set()
    specialty_keys: set[tuple[str, str]] = set()
    for index, row in enumerate(data["formations"]):
        where = f"formations[{index}]"
        if not isinstance(row, dict):
            raise ValueError(f"{where} must be an object")
        code = _required_text(row, "code", where, 50)
        institution_code = _required_text(row, "institution_code", where, 20)
        _required_text(row, "name", where, 255)
        _required_text(row, "kind", where, 50)
        if institution_code.casefold() not in institutions:
            raise ValueError(f"{where} references unknown institution {institution_code!r}")
        if code.casefold() in formation_codes:
            raise ValueError(f"duplicate formation code {code!r}")
        if row.get("is_demo") is not False:
            raise ValueError(f"{where} is not marked as source-backed data")
        _validate_provenance(row, where)
        formation_codes.add(code.casefold())
        specialties = row.get("specialties")
        if not isinstance(specialties, list):
            raise ValueError(f"{where}.specialties must be a list")
        for specialty_index, specialty in enumerate(specialties):
            specialty_where = f"{where}.specialties[{specialty_index}]"
            if not isinstance(specialty, dict):
                raise ValueError(f"{specialty_where} must be an object")
            specialty_code = _required_text(specialty, "code", specialty_where, 50)
            _required_text(specialty, "name", specialty_where, 255)
            key = (code.casefold(), specialty_code.casefold())
            if key in specialty_keys:
                raise ValueError(f"duplicate specialty key {key!r}")
            if specialty.get("is_demo") is not False:
                raise ValueError(f"{specialty_where} is not marked as source-backed data")
            _validate_provenance(specialty, specialty_where)
            specialty_keys.add(key)

    subject_codes: set[str] = set()
    for index, row in enumerate(data["subjects"]):
        where = f"subjects[{index}]"
        if not isinstance(row, dict):
            raise ValueError(f"{where} must be an object")
        code = _required_text(row, "code", where, 50)
        _required_text(row, "name", where, 255)
        if code.casefold() in subject_codes:
            raise ValueError(f"duplicate subject code {code!r}")
        if row.get("is_demo") is not False:
            raise ValueError(f"{where} is not marked as source-backed data")
        _validate_provenance(row, where)
        subject_codes.add(code.casefold())

    for index, row in enumerate(data["programs"]):
        where = f"programs[{index}]"
        if not isinstance(row, dict):
            raise ValueError(f"{where} must be an object")
        formation_code = _required_text(row, "formation_code", where, 50)
        specialty_code = _required_text(row, "specialty_code", where, 50)
        academic_year = _required_text(row, "academic_year", where, 9)
        duration = row.get("duration_semesters")
        if not ACADEMIC_YEAR.fullmatch(academic_year):
            raise ValueError(f"{where}.academic_year must use YYYY-YYYY format")
        if isinstance(duration, bool) or not isinstance(duration, int) or duration <= 0:
            raise ValueError(f"{where}.duration_semesters must be explicitly scraped and positive")
        if (formation_code.casefold(), specialty_code.casefold()) not in specialty_keys:
            raise ValueError(f"{where} references an unknown formation/specialty")
        if row.get("is_demo") is not False:
            raise ValueError(f"{where} is not marked as source-backed data")
        _validate_provenance(row, where)
        program_subjects = row.get("subjects", [])
        if not isinstance(program_subjects, list):
            raise ValueError(f"{where}.subjects must be a list")
        for subject_index, program_subject in enumerate(program_subjects):
            subject_where = f"{where}.subjects[{subject_index}]"
            if not isinstance(program_subject, dict):
                raise ValueError(f"{subject_where} must be an object")
            subject_code = _required_text(program_subject, "subject_code", subject_where, 50)
            semester = program_subject.get("semester")
            credits = program_subject.get("credits")
            if subject_code.casefold() not in subject_codes:
                raise ValueError(f"{subject_where} references unknown subject {subject_code!r}")
            if isinstance(semester, bool) or not isinstance(semester, int) or not 1 <= semester <= duration:
                raise ValueError(f"{subject_where}.semester must be within the scraped program duration")
            if credits is None or isinstance(credits, bool):
                raise ValueError(f"{subject_where}.credits must be explicitly scraped")
            if program_subject.get("is_demo") is not False:
                raise ValueError(f"{subject_where} is not marked as source-backed data")

    for index, row in enumerate(data["tuition_fees"]):
        where = f"tuition_fees[{index}]"
        if not isinstance(row, dict):
            raise ValueError(f"{where} must be an object")
        formation_code = _required_text(row, "formation_code", where, 50)
        academic_year = _required_text(row, "academic_year", where, 9)
        _required_text(row, "fee_type", where, 30)
        amount = row.get("amount")
        if formation_code.casefold() not in formation_codes:
            raise ValueError(f"{where} references unknown formation {formation_code!r}")
        if not ACADEMIC_YEAR.fullmatch(academic_year):
            raise ValueError(f"{where}.academic_year must use YYYY-YYYY format")
        if amount is None or isinstance(amount, bool) or float(amount) < 0:
            raise ValueError(f"{where}.amount must be an explicitly scraped non-negative number")
        if row.get("is_demo") is not False:
            raise ValueError(f"{where} is not marked as source-backed data")
        _validate_provenance(row, where)

    return data


def load_source(path: str | Path = DEFAULT_SOURCE) -> dict[str, Any]:
    source_path = Path(path)
    try:
        data = json.loads(source_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read scraped catalog JSON {source_path}: {exc}") from exc
    return _validate_source(data)


def _source_note(row: dict[str, Any]) -> str | None:
    note = row.get("source_note")
    provenance = row.get("provenance")
    if not isinstance(provenance, dict):
        return note if isinstance(note, str) else None
    url = provenance.get("source_url")
    consulted_on = provenance.get("consulted_on")
    needs_review = provenance.get("needs_review", row.get("needs_review", True))
    generated = f"Source: {url}; consulted {consulted_on}; needs_review={str(bool(needs_review)).lower()}"
    return generated if isinstance(url, str) and isinstance(consulted_on, str) else note


def _upsert_source_row(
    session: Session,
    model: type[Any],
    natural_key: dict[str, Any],
    values: dict[str, Any],
) -> tuple[Any, bool]:
    row = session.scalar(select(model).filter_by(**natural_key))
    created = row is None
    if row is not None and hasattr(row, "is_demo") and row.is_demo:
        raise ValueError(
            f"refusing to overwrite demo row in {model.__tablename__} for {natural_key}"
        )
    if created:
        row = model(**natural_key, **values)
        session.add(row)
    else:
        for field, value in values.items():
            setattr(row, field, value)
    session.flush()
    return row, created


def load(session: Session, data: dict[str, Any]) -> dict[str, dict[str, int]]:
    """Upsert only the source-backed entities emitted by the IIT scraper."""
    data = _validate_source(data)
    counts: dict[str, dict[str, int]] = {
        table: {"created": 0, "updated": 0}
        for table in ("institution", "formation", "specialty", "subject", "program", "program_subject", "tuition_fee")
    }

    def record(table: str, result: tuple[Any, bool]) -> Any:
        row, created = result
        stats = counts.setdefault(table, {"created": 0, "updated": 0})
        stats["created" if created else "updated"] += 1
        return row

    institutions: dict[str, Institution] = {}
    for item in data["institutions"]:
        code = item["code"].strip()
        institutions[code.casefold()] = record(
            "institution",
            _upsert_source_row(
                session,
                Institution,
                {"code": code},
                {"name": item["name"].strip(), "website_url": item.get("website_url")},
            ),
        )

    formations: dict[str, Formation] = {}
    specialties: dict[tuple[str, str], Specialty] = {}
    for item in data["formations"]:
        code = item["code"].strip()
        institution = institutions[item["institution_code"].strip().casefold()]
        formation = record(
            "formation",
            _upsert_source_row(
                session,
                Formation,
                {"institution_id": institution.id, "code": code},
                {
                    "name": item["name"].strip(),
                    "kind": item["kind"].strip(),
                    "description": item.get("description"),
                    "is_demo": False,
                    "source_note": _source_note(item),
                },
            ),
        )
        formations[code.casefold()] = formation

        for specialty_item in item["specialties"]:
            specialty_code = specialty_item["code"].strip()
            specialty = record(
                "specialty",
                _upsert_source_row(
                    session,
                    Specialty,
                    {"formation_id": formation.id, "code": specialty_code},
                    {
                        "name": specialty_item["name"].strip(),
                        "description": specialty_item.get("description"),
                        "is_demo": False,
                        "source_note": _source_note(specialty_item),
                    },
                ),
            )
            specialties[(code.casefold(), specialty_code.casefold())] = specialty

    subjects: dict[str, Subject] = {}
    for item in data["subjects"]:
        code = item["code"].strip()
        subjects[code.casefold()] = record(
            "subject",
            _upsert_source_row(
                session,
                Subject,
                {"code": code},
                {
                    "name": item["name"].strip(),
                    "description": item.get("description"),
                    "is_demo": False,
                    "source_note": _source_note(item),
                },
            ),
        )

    for item in data["programs"]:
        formation_code = item["formation_code"].strip().casefold()
        specialty_code = item["specialty_code"].strip().casefold()
        academic_year = item["academic_year"].strip()
        specialty = specialties[(formation_code, specialty_code)]
        program = record(
            "program",
            _upsert_source_row(
                session,
                Program,
                {"specialty_id": specialty.id, "academic_year": academic_year},
                {
                    "duration_semesters": item["duration_semesters"],
                    "description": item.get("description"),
                    "is_demo": False,
                    "source_note": _source_note(item),
                },
            ),
        )
        for program_subject in item.get("subjects", []):
            subject = subjects[program_subject["subject_code"].strip().casefold()]
            record(
                "program_subject",
                _upsert_source_row(
                    session,
                    ProgramSubject,
                    {"program_id": program.id, "subject_id": subject.id},
                    {
                        "semester": program_subject["semester"],
                        "credits": program_subject["credits"],
                        "is_optional": bool(program_subject.get("is_optional", False)),
                    },
                ),
            )

    for item in data["tuition_fees"]:
        formation_code = item["formation_code"].strip().casefold()
        record(
            "tuition_fee",
            _upsert_source_row(
                session,
                TuitionFee,
                {
                    "formation_id": formations[formation_code].id,
                    "academic_year": item["academic_year"].strip(),
                    "fee_type": item["fee_type"].strip(),
                },
                {
                    "amount": item["amount"],
                    "currency": item.get("currency", "TND"),
                    "is_demo": False,
                    "source_note": _source_note(item),
                },
            ),
        )

    return counts


def ensure_non_production(app_env: str) -> None:
    if app_env.casefold() in {"prod", "production"}:
        raise ValueError("Refusing to load scraped catalog data while APP_ENV is production")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=DEFAULT_SOURCE, help="scraper catalog JSON")
    parser.add_argument("--dry-run", action="store_true", help="roll back after reporting the changes")
    args = parser.parse_args()

    try:
        ensure_non_production(settings.app_env)
        data = load_source(args.file)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    session = SessionLocal()
    try:
        with session.begin():
            counts = load(session, data)
            if args.dry_run:
                raise _DryRunComplete(counts)
    except _DryRunComplete as dry_run:
        print("Dry run complete; transaction rolled back.")
        print_counts(dry_run.counts)
        return
    finally:
        session.close()

    print("Scraped catalog committed.")
    print_counts(counts)


def print_counts(counts: dict[str, dict[str, int]]) -> None:
    for table, values in sorted(counts.items()):
        print(f"{table}: created={values['created']}, updated={values['updated']}")


class _DryRunComplete(Exception):
    def __init__(self, counts: dict[str, dict[str, int]]) -> None:
        self.counts = counts


if __name__ == "__main__":
    main()
