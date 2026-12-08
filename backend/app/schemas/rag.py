from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.llm.schemas import ChatTurn

RAG_QUESTION_MAX_LENGTH = 2000
RAG_HISTORY_MAX_TURNS = 20


class RAGAnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str = Field(min_length=1, max_length=RAG_QUESTION_MAX_LENGTH)
    institution: str | None = Field(default=None, min_length=1, max_length=20)
    formation_id: int | None = Field(default=None, gt=0, strict=True)
    category: Literal[
        "admission", "programme", "reglement", "frais", "calendrier", "autre"
    ] | None = None
    history: list[ChatTurn] = Field(default_factory=list, max_length=RAG_HISTORY_MAX_TURNS)

    @field_validator("question")
    @classmethod
    def question_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Question must not be blank.")
        return value

    @field_validator("institution")
    @classmethod
    def institution_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Institution must not be blank.")
        return value


class RAGSourceResponse(BaseModel):
    passage_id: int
    document_id: int
    version_id: int
    title: str
    category: str
    institution: str
    page: int | None
    section: str | None
    score: float
    excerpt: str = Field(max_length=300)


class RAGAnswerResponse(BaseModel):
    answer: str
    grounded: bool
    sources: list[RAGSourceResponse]
    model: str
    request_id: str
