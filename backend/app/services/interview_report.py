"""SA-80: evaluate the interview answers against the criteria and build the report.

The evaluation is deterministic and explainable, like the question choice of
SA-79: each criterion of a question (SA-78) lists indicators, the things a
good answer is expected to mention. For every answer (main answer + follow-up):

- each indicator is found or not in the answer (accents, case and plural
  ignored; an indicator of several words needs half of them, every number
  it contains is required);
- a criterion scores 0 to 4 (share of its indicators found);
- the question scores the weighted average of its criteria.

An answer is not evaluated, and is listed "à vérifier" for a responsable,
when the keyword check cannot be trusted: no answer, too short, a copy of the
question, a repeated text, written in Arabic or Arabizi, or a question with
no indicator. The level comes from the evaluated answers only.

The report is informative: it never changes the pre-registration and does
not replace the opinion of the interviewer (architecture: the decision stays
human).
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.interview import InterviewAnswer, InterviewCriterion, InterviewQuestion, InterviewSession

MIN_WORDS = 8
COPY_RATIO = 0.7
REPEAT_RATIO = 0.4
MIN_EVALUATED = 2
CRITERION_MAX = 4
STRENGTH_MIN = 3.0
DIFFICULTY_MAX = 1.0
LEVELS = ((75, "solide"), (50, "satisfaisant"), (25, "fragile"), (0, "insuffisant"))
NOT_EVALUABLE = "non évaluable"
NOTICE = (
    "Évaluation automatique indicative, fondée sur les éléments attendus pour chaque critère. "
    "Elle ne remplace pas l'avis du responsable d'entretien et ne modifie pas la préinscription."
)

_STOPWORDS = frozenset(
    "les des une avec pour dans par sur est qui que aux ses son leur mes mon vos votre nos notre "
    "cette ces mais car donc pas plus tres bien".split()
)
_ARABIC_SCRIPT = re.compile(r"[؀-ۿ]")
# A digit used as a letter (3 = ع, 7 = ح...), but not French ordinals (2eme, 3e).
_ARABIZI = re.compile(r"\b[a-z]*[2379](?!eme\b|em\b|er\b|e\b)[a-z]+\b|\b(?:chnowa|kifech|nheb|3lech|barcha|famma|ya3ni)\b")


# --- text helpers -----------------------------------------------------------------------


def _ascii(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", _ascii(text)) if t]


def _significant(text: str) -> list[str]:
    return [t for t in _tokens(text) if t.isdigit() or (len(t) > 2 and t not in _STOPWORDS)]


def _stem(word: str) -> str:
    if word.isdigit():
        return word
    if len(word) > 4 and word[-1] in "sx":
        word = word[:-1]
    return word[:6]


def indicator_found(indicator: str, answer_stems: set[str]) -> bool:
    words = _significant(indicator)
    if not words:
        return False
    numbers = [w for w in words if w.isdigit()]
    if any(n not in answer_stems for n in numbers):
        return False
    others = [w for w in words if not w.isdigit()]
    if not others:
        return True
    found = sum(_stem(w) in answer_stems for w in others)
    return found >= math.ceil(len(others) / 2)


def unreliable_reason(answer: str, prompt: str) -> str | None:
    """Why the keyword check cannot be trusted for this answer (None: it can)."""
    if not answer.strip():
        return "Pas de réponse."
    if _ARABIC_SCRIPT.search(answer) or len(_ARABIZI.findall(_ascii(answer))) >= 2:
        return "Réponse en arabe ou en arabizi : à évaluer par un responsable."
    words = _tokens(answer)
    if len(words) < MIN_WORDS:
        return "Réponse trop courte pour être évaluée."
    significant = _significant(answer)
    prompt_words = set(_significant(prompt))
    if significant and sum(w in prompt_words for w in significant) / len(significant) >= COPY_RATIO:
        return "La réponse reprend surtout la question."
    if len(words) >= 10 and len(set(words)) / len(words) < REPEAT_RATIO:
        return "Réponse répétitive."
    return None


# --- report -----------------------------------------------------------------------------


@dataclass
class CriterionResult:
    label: str
    weight: float
    score: float | None
    found: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


@dataclass
class QuestionResult:
    question_id: int
    category: str
    prompt: str
    answer: str
    score: float | None  # 0..4, None when not evaluated
    reliable: bool
    reason: str | None
    criteria: list[CriterionResult]


@dataclass
class Report:
    session_id: int
    status: str
    level: str
    score: int | None  # 0..100
    evaluated: int
    to_check: int
    strengths: list[str]
    difficulties: list[str]
    summary: str
    questions: list[QuestionResult]
    notice: str = NOTICE


def _evaluate_question(question: InterviewQuestion, criteria: list[InterviewCriterion], answer: str) -> QuestionResult:
    reason = unreliable_reason(answer, f"{question.prompt} {question.follow_up or ''}")
    if reason is None and not any(c.indicators for c in criteria):
        reason = "Aucun élément attendu n'est défini pour cette question."
    stems = {_stem(w) for w in _tokens(answer)}
    results = []
    for criterion in criteria:
        found = [i for i in criterion.indicators if indicator_found(i, stems)]
        missing = [i for i in criterion.indicators if i not in found]
        score = None
        if reason is None and criterion.indicators:
            score = round(CRITERION_MAX * len(found) / len(criterion.indicators), 2)
        results.append(CriterionResult(criterion.label, float(criterion.weight), score, found, missing))
    scored = [c for c in results if c.score is not None]
    total_weight = sum(c.weight for c in scored)
    score = round(sum(c.score * c.weight for c in scored) / total_weight, 2) if scored else None
    return QuestionResult(
        question_id=question.id, category=question.category, prompt=question.prompt, answer=answer,
        score=score, reliable=reason is None, reason=reason, criteria=results,
    )


def _level(percent: int | None) -> str:
    if percent is None:
        return NOT_EVALUABLE
    return next(label for limit, label in LEVELS if percent >= limit)


def _summary(level: str, percent: int | None, evaluated: int, to_check: int,
             strengths: list[str], difficulties: list[str]) -> str:
    if percent is None:
        text = f"Niveau {NOT_EVALUABLE} : seulement {evaluated} réponse(s) évaluable(s) automatiquement."
    else:
        text = f"Niveau {level} ({percent}/100) sur {evaluated} réponse(s) évaluée(s)."
    if strengths:
        text += " Points forts : " + "; ".join(strengths) + "."
    if difficulties:
        text += " Difficultés : " + "; ".join(difficulties) + "."
    if to_check:
        text += f" {to_check} réponse(s) à vérifier par un responsable."
    return text


def build_report(db: Session, session: InterviewSession) -> Report:
    """The report of a finished (or abandoned) interview session."""
    answers = list(db.scalars(
        select(InterviewAnswer).where(InterviewAnswer.session_id == session.id).order_by(InterviewAnswer.id)
    ))
    by_question: dict[int, list[str]] = {}
    for a in answers:
        by_question.setdefault(a.question_id, []).append(a.answer)

    questions: list[QuestionResult] = []
    for entry in session.plan:
        question = db.get(InterviewQuestion, entry["question_id"])
        criteria = list(db.scalars(
            select(InterviewCriterion)
            .where(InterviewCriterion.question_id == question.id)
            .order_by(InterviewCriterion.id)
        ))
        answer = "\n".join(by_question.get(question.id, []))  # main answer + follow-up
        questions.append(_evaluate_question(question, criteria, answer))

    evaluated = [q for q in questions if q.reliable and q.score is not None]
    percent = None
    if len(evaluated) >= MIN_EVALUATED:
        percent = round(100 * sum(q.score for q in evaluated) / (CRITERION_MAX * len(evaluated)))
    strengths, difficulties = [], []
    for q in evaluated:
        for c in q.criteria:
            if c.score is None:
                continue
            if c.score >= STRENGTH_MIN:
                strengths.append(f"{c.label} ({q.category})")
            elif c.score <= DIFFICULTY_MAX:
                difficulties.append(f"{c.label} ({q.category}) : non abordé — {', '.join(c.missing)}")
    level = _level(percent)
    to_check = sum(not q.reliable for q in questions)
    return Report(
        session_id=session.id, status=session.status, level=level, score=percent,
        evaluated=len(evaluated), to_check=to_check, strengths=strengths, difficulties=difficulties,
        summary=_summary(level, percent, len(evaluated), to_check, strengths, difficulties),
        questions=questions,
    )
