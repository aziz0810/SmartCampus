"""Load the demo interview question bank (SA-78).

    python -m seed.load_interview_bank            # from backend/

Questions are shared (no institution), marked is_demo and upserted by their
prompt, so re-running updates them instead of duplicating. Refused when
APP_ENV is production.
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import delete, select

from app.config import settings
from app.db import SessionLocal
from app.models.interview import InterviewCriterion, InterviewQuestion
from seed.load_demo_data import ensure_non_production

BANK_PATH = Path(__file__).with_name("interview_questions.json")
SOURCE_NOTE = "Question fictive de démonstration (SA-78) : à valider par un responsable."


def load(session) -> dict[str, int]:
    data = json.loads(BANK_PATH.read_text(encoding="utf-8"))
    counts = {"created": 0, "updated": 0}
    for item in data["questions"]:
        question = session.scalar(select(InterviewQuestion).where(
            InterviewQuestion.prompt == item["prompt"], InterviewQuestion.institution_id.is_(None)))
        if question is None:
            question = InterviewQuestion(prompt=item["prompt"])
            session.add(question)
            counts["created"] += 1
        else:
            counts["updated"] += 1
        question.category = item["category"]
        question.formation_kind = item["formation_kind"]
        question.difficulty = item["difficulty"]
        question.tags = item["tags"]
        question.follow_up = item["follow_up"]
        question.is_active = True
        question.is_demo = True
        question.source_note = SOURCE_NOTE
        session.flush()
        session.execute(delete(InterviewCriterion).where(InterviewCriterion.question_id == question.id))
        for criterion in item["criteria"]:
            session.add(InterviewCriterion(question_id=question.id, **criterion))
    return counts


def main() -> None:
    ensure_non_production(settings.app_env)
    with SessionLocal() as session:
        counts = load(session)
        session.commit()
    print(f"Interview bank loaded: {counts}")


if __name__ == "__main__":
    main()
