"""Bounded, metadata-only assembly of model context messages."""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from typing import Sequence

from app.llm.base import LLMContextLimitError

logger = logging.getLogger(__name__)

# This is deliberately named an estimate. Ollama reports exact prompt_eval_count
# only after inference and the project does not ship a Qwen tokenizer.
_ASCII_CHARS_PER_ESTIMATED_TOKEN = 4.0


@dataclass(frozen=True, slots=True)
class ContextPart:
    """A named, ordered group of messages; history may be trimmed from its start."""

    name: str
    messages: tuple[dict[str, str], ...]
    required: bool = True


@dataclass(frozen=True, slots=True)
class ContextAssembly:
    messages: list[dict[str, str]]
    estimated_input_tokens: int
    input_budget_tokens: int
    dropped_history_messages: int


def _message_estimate(message: dict[str, str]) -> int:
    # ASCII uses a rough 4-character ratio. For non-ASCII content, use UTF-8
    # bytes as a conservative byte-fallback estimate (especially for Arabic).
    # Include a small per-message allowance for role and chat framing.
    text = message.get("role", "") + message.get("content", "")
    ascii_characters = sum(ord(char) < 128 for char in text)
    non_ascii_bytes = sum(len(char.encode("utf-8")) for char in text if ord(char) >= 128)
    return math.ceil(ascii_characters / _ASCII_CHARS_PER_ESTIMATED_TOKEN) + non_ascii_bytes + 8


def _parts_estimate(parts: Sequence[ContextPart]) -> int:
    return sum(_message_estimate(message) for part in parts for message in part.messages)


def assemble_context(
    parts: Sequence[ContextPart],
    *,
    context_tokens: int,
    output_tokens: int,
    safety_tokens: int,
) -> ContextAssembly:
    """Flatten ordered context parts and drop oldest history until the budget fits.

    Prompts, tool schemas/results, passages, and the current question are never
    silently cut. If those required parts cannot fit, fail closed before Ollama.
    Logs contain only names and sizes, never message content.
    """
    if context_tokens <= 0 or output_tokens < 0 or safety_tokens < 0:
        raise ValueError("Context and output budgets must be nonnegative.")

    input_budget = context_tokens - output_tokens - safety_tokens
    if input_budget <= 0:
        raise ValueError("The configured context window leaves no input budget.")

    normalized: list[ContextPart] = []
    for part in parts:
        has_non_string = any(
            not isinstance(value, str)
            for message in part.messages
            for value in message.values()
        )
        if not part.name or has_non_string:
            raise ValueError("Context parts need a name and string message fields.")
        normalized.append(
            ContextPart(
                part.name,
                tuple(dict(message) for message in part.messages),
                part.required,
            )
        )

    dropped = 0
    estimate = _parts_estimate(normalized)
    # Only conversation history is discardable. Preserve its newest messages.
    while estimate > input_budget:
        history_index = next(
            (
                index
                for index, part in enumerate(normalized)
                if part.name == "history" and not part.required and part.messages
            ),
            None,
        )
        if history_index is None:
            logger.warning(
                json.dumps(
                    {
                        "event": "llm_context_over_budget",
                        "estimated_input_tokens": estimate,
                        "input_budget_tokens": input_budget,
                        "part_names": [part.name for part in normalized],
                    },
                    separators=(",", ":"),
                )
            )
            raise LLMContextLimitError()
        old = normalized[history_index]
        normalized[history_index] = ContextPart(old.name, old.messages[1:], old.required)
        dropped += 1
        estimate = _parts_estimate(normalized)

    messages = [message for part in normalized for message in part.messages]
    part_sizes = [
        {
            "name": part.name,
            "messages": len(part.messages),
            "utf8_bytes": sum(
                len(message.get("content", "").encode("utf-8"))
                + len(message.get("role", "").encode("utf-8"))
                for message in part.messages
            ),
            "estimated_tokens": sum(_message_estimate(message) for message in part.messages),
        }
        for part in normalized
    ]
    logger.info(
        json.dumps(
            {
                "event": "llm_context_assembled",
                "estimated_input_tokens": estimate,
                "input_budget_tokens": input_budget,
                "dropped_history_messages": dropped,
                "parts": part_sizes,
                "token_counts_are_estimates": True,
            },
            separators=(",", ":"),
        )
    )
    return ContextAssembly(messages, estimate, input_budget, dropped)
