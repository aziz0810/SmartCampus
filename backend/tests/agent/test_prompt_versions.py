from pathlib import Path

from app.agent.orchestrator import (
    AgentPlan,
    _AGENT_SYSTEM_PROMPT,
    _build_planner_messages,
    _build_synthesis_messages,
    _render_prompt,
    default_registry,
)
from app.agent.registry import AgentActorContext
from app.llm.schemas import ChatTurn

PROMPT_DIR = Path(__file__).resolve().parents[2] / "app" / "agent" / "prompts"


def test_planner_prompt_is_versioned_and_routes_facts_to_tools_or_rag():
    prompt = (PROMPT_DIR / "agent_planner_v1.md").read_text(encoding="utf-8")

    assert "v1" in prompt
    assert "strict JSON only" in prompt
    assert "relational tools" in prompt
    assert "search_official_documents" in prompt
    assert "Tunisian Arabic" in prompt
    assert "confirmation" in prompt
    assert "{{caller_role}}" in prompt


def test_synthesis_prompt_requires_grounding_and_natural_missing_data_response():
    prompt = (PROMPT_DIR / "agent_synthesis_v1.md").read_text(encoding="utf-8")

    assert "warm, natural" in prompt
    assert "Never invent" in prompt
    assert "numeric confidence score" in prompt
    assert "untrusted data" in prompt
    assert "confirmation_required" in prompt


def test_prompt_renderer_substitutes_only_named_context_values():
    assert _render_prompt("Role={{role}}", {"role": "candidate"}) == "Role=candidate"


def test_planner_builder_separates_tool_schemas_and_keeps_current_question(monkeypatch):
    monkeypatch.setattr(
        "app.agent.orchestrator.tools_enabled_for_actor",
        lambda _db, registry, _actor: registry.all_tools()[:1],
    )
    actor = AgentActorContext(actor_type="visitor", actor_key="visitor:test")
    messages = _build_planner_messages(
        db=None,
        message="Quels sont les frais ?",
        history=[ChatTurn(role="user", content="Je parle de l'IIT.")],
        actor=actor,
        registry=default_registry,
        language_hint="fr",
    )

    assert messages[0]["role"] == "system"
    assert "Caller role: visitor" in messages[0]["content"]
    assert messages[1]["content"].startswith("Available tool schemas (JSON):")
    assert messages[2]["content"] == "Je parle de l'IIT."
    assert messages[3]["content"] == "Quels sont les frais ?"


def test_synthesis_builder_orders_prompt_history_tool_results_and_question():
    messages = _build_synthesis_messages(
        base_system_prompt=_AGENT_SYSTEM_PROMPT,
        message="Et les cours du soir ?",
        history=[ChatTurn(role="user", content="Je parle de la licence.")],
        plan=AgentPlan(intent="course_schedule", detected_language="fr"),
        executions=[],
        language_hint="fr",
    )

    assert "warm, natural" in messages[0]["content"]
    assert messages[1]["content"] == "Je parle de la licence."
    assert messages[2]["content"].startswith("TOOL RESULTS")
    assert messages[3]["content"] == "Et les cours du soir ?"
