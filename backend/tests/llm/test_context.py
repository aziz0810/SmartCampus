from __future__ import annotations

import logging

import pytest

from app.llm.base import LLMContextLimitError
from app.llm.context import ContextPart, assemble_context


def test_assembly_keeps_order_and_drops_oldest_history_first():
    result = assemble_context(
        [
            ContextPart("system_prompt", ({"role": "system", "content": "SYS"},)),
            ContextPart(
                "history",
                (
                    {"role": "user", "content": "old" * 20},
                    {"role": "assistant", "content": "recent" * 5},
                ),
                required=False,
            ),
            ContextPart("current_question", ({"role": "user", "content": "question"},)),
        ],
        context_tokens=45,
        output_tokens=0,
        safety_tokens=0,
    )

    assert [message["content"] for message in result.messages] == [
        "SYS",
        "recent" * 5,
        "question",
    ]
    assert result.dropped_history_messages == 1
    assert result.estimated_input_tokens <= result.input_budget_tokens


def test_assembly_fails_closed_when_required_parts_do_not_fit():
    with pytest.raises(LLMContextLimitError):
        assemble_context(
            [
                ContextPart("system_prompt", ({"role": "system", "content": "S" * 100},)),
                ContextPart("current_question", ({"role": "user", "content": "Q" * 100},)),
            ],
            context_tokens=20,
            output_tokens=0,
            safety_tokens=0,
        )


def test_assembly_logs_sizes_without_logging_content(caplog):
    private_value = "private-user-message-credential@example.invalid"
    with caplog.at_level(logging.INFO, logger="app.llm.context"):
        result = assemble_context(
            [
                ContextPart("system_prompt", ({"role": "system", "content": "system"},)),
                ContextPart("current_question", ({"role": "user", "content": private_value},)),
            ],
            context_tokens=100,
            output_tokens=10,
            safety_tokens=10,
        )

    assert private_value not in caplog.text
    assert "estimated_input_tokens" in caplog.text
    assert "token_counts_are_estimates" in caplog.text
    assert result.messages[-1]["content"] == private_value
