"""SA-57: RAG evaluation set (corpus + questions) and its consistency checks.

``corpus.json`` holds small fictional documents, page by page. Each line of
``questions.jsonl`` is a French question with:

- ``topic``: formations, prerequis, admission, tarifs, calendrier, reglement
  or hors_corpus;
- ``answerable``: false when the corpus does not contain the answer (the
  assistant must then say it cannot confirm and give no source);
- ``sources``: the document pages that answer it (``doc`` key + ``page``);
- ``facts``: short phrases that a correct answer must contain; each one
  appears word for word in one of the source pages.

Run ``python -m eval.rag.dataset`` from the repository root to check the set.
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORPUS_FILE = HERE / "corpus.json"
QUESTIONS_FILE = HERE / "questions.jsonl"

TOPICS = ("formations", "prerequis", "admission", "tarifs", "calendrier", "reglement", "hors_corpus")
CATEGORIES = ("admission", "programme", "reglement", "frais", "calendrier", "autre")
MIN_UNANSWERABLE = 8


@dataclass(frozen=True)
class Page:
    number: int
    heading: str
    text: str


@dataclass(frozen=True)
class CorpusDocument:
    key: str
    title: str
    category: str
    pages: tuple[Page, ...]

    def page(self, number: int) -> Page | None:
        return next((p for p in self.pages if p.number == number), None)


@dataclass(frozen=True)
class Source:
    doc: str
    page: int


@dataclass(frozen=True)
class Question:
    id: str
    topic: str
    question: str
    answerable: bool
    sources: tuple[Source, ...]
    facts: tuple[str, ...]


def normalize(text: str) -> str:
    """Lower case, one kind of apostrophe and spaces, no space inside numbers ("2 700" = "2700")."""
    text = unicodedata.normalize("NFKC", text).casefold()
    text = text.replace("’", "'").replace(" ", " ").replace(" ", " ")
    text = " ".join(text.split())
    return re.sub(r"(?<=\d) (?=\d)", "", text)


def load_corpus(path: Path = CORPUS_FILE) -> dict[str, CorpusDocument]:
    data = json.loads(path.read_text(encoding="utf-8"))
    documents: dict[str, CorpusDocument] = {}
    for raw in data["documents"]:
        pages = tuple(Page(p["page"], p["heading"], p["text"]) for p in raw["pages"])
        documents[raw["key"]] = CorpusDocument(raw["key"], raw["title"], raw["category"], pages)
    return documents


def load_questions(path: Path = QUESTIONS_FILE) -> list[Question]:
    questions = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        raw = json.loads(line)
        questions.append(
            Question(
                id=raw["id"],
                topic=raw["topic"],
                question=raw["question"],
                answerable=raw["answerable"],
                sources=tuple(Source(s["doc"], s["page"]) for s in raw["sources"]),
                facts=tuple(raw["facts"]),
            )
        )
    return questions


def validate(corpus: dict[str, CorpusDocument], questions: list[Question]) -> list[str]:
    """Return the problems found (empty list: the set is consistent)."""
    problems: list[str] = []
    for document in corpus.values():
        if document.category not in CATEGORIES:
            problems.append(f"{document.key}: unknown category {document.category!r}")
        numbers = [p.number for p in document.pages]
        if numbers != list(range(1, len(numbers) + 1)):
            problems.append(f"{document.key}: pages must be numbered 1..n")
        for page in document.pages:
            if not page.text.strip():
                problems.append(f"{document.key} p.{page.number}: empty page")

    ids = Counter(q.id for q in questions)
    problems += [f"{i}: duplicate id" for i, n in ids.items() if n > 1]
    texts = Counter(normalize(q.question) for q in questions)
    problems += [f"duplicate question: {t!r}" for t, n in texts.items() if n > 1]

    for q in questions:
        if q.topic not in TOPICS:
            problems.append(f"{q.id}: unknown topic {q.topic!r}")
        if not q.question.strip():
            problems.append(f"{q.id}: empty question")
        if not q.answerable:
            if q.sources or q.facts or q.topic != "hors_corpus":
                problems.append(f"{q.id}: an unanswerable question has no source, no fact and topic hors_corpus")
            continue
        if q.topic == "hors_corpus":
            problems.append(f"{q.id}: an answerable question cannot be hors_corpus")
        if not q.sources:
            problems.append(f"{q.id}: no source")
        if not q.facts:
            problems.append(f"{q.id}: no fact to check")
        pages = []
        for source in q.sources:
            document = corpus.get(source.doc)
            page = document.page(source.page) if document else None
            if page is None:
                problems.append(f"{q.id}: source {source.doc} p.{source.page} does not exist")
            else:
                pages.append(normalize(page.text))
        for fact in q.facts:
            if pages and not any(normalize(fact) in text for text in pages):
                problems.append(f"{q.id}: fact {fact!r} is not in its source pages")

    if sum(not q.answerable for q in questions) < MIN_UNANSWERABLE:
        problems.append(f"fewer than {MIN_UNANSWERABLE} unanswerable questions")
    covered = {q.topic for q in questions}
    problems += [f"no question for topic {t!r}" for t in TOPICS if t not in covered]
    return problems


def summary(corpus: dict[str, CorpusDocument], questions: list[Question]) -> str:
    topics = Counter(q.topic for q in questions)
    pages = sum(len(d.pages) for d in corpus.values())
    lines = [
        f"{len(corpus)} documents, {pages} pages; {len(questions)} questions "
        f"({sum(q.answerable for q in questions)} answerable, {sum(not q.answerable for q in questions)} without answer)",
        "by topic: " + ", ".join(f"{t} {topics[t]}" for t in TOPICS),
    ]
    return "\n".join(lines)


def main() -> int:
    corpus, questions = load_corpus(), load_questions()
    problems = validate(corpus, questions)
    print(summary(corpus, questions))
    for problem in problems:
        print("ERROR", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
