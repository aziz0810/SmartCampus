# Phase 1 — Prompts and context

**Branch:** `feature/AZ-ai-1-prompt-context`  
**Base:** `origin/master` at `5e96072`  
**Model decision:** keep `qwen3:8b`; no new model comparison is part of this phase.

## Prompt ownership and routing

| Prompt | Owner/module | Purpose and contract |
|---|---|---|
| `backend/app/llm/prompts/system_orientation_v1.md` | `app/llm/factory.py` | Direct chat role, language, source limits, and safe missing-data behavior. |
| `backend/app/agent/prompts/agent_orientation_v1.md` | `app/agent/orchestrator.py` | Shared assistant voice and catalogue/document evidence rules. |
| `backend/app/agent/prompts/agent_planner_v1.md` | `app/agent/orchestrator.py` | Strict JSON intent/tool plan; multilingual parsing; untrusted input; permission-aware tool choice. |
| `backend/app/agent/prompts/agent_synthesis_v1.md` | `app/agent/orchestrator.py` | Natural final answer grounded in tool results and citations; clear missing-data and confirmation behavior. |
| `backend/app/rag/prompts/rag_answer_v1.md` | `app/rag/answer.py` | Passage-grounded answer and citation behavior. |

Prompts are versioned files. Template substitutions are limited to caller role, detected intent/language, optional language hint, and the tool schema section. The planner uses the following routing contract:

- Exact catalogue and application facts → relational tools.
- Published rules, procedures, dates, and documentary evidence → official-document retrieval; use a relational tool too when the question also asks for structured data.
- Mutating actions → tools only after the user supplies the choice; server-side confirmation remains required.
- General chat that needs no institution-specific fact → no tool.

The synthesis prompt asks for a natural, helpful answer, but grounding remains strict. It does not ask the model to invent a confidence score. Missing evidence is described as a gap in the current sources, not as proof that an offering does not exist.

Tool descriptions remain beside their typed `AgentToolSpec` registrations because they describe the live schema and handler. They are serialized as a separate context part; Phase 2 will complete the per-tool use/not-use, output, timeout, error, and permission contracts. They are not treated as an alternate system prompt.

## Context assembly

`backend/app/llm/context.py` is the shared builder used by direct chat, both agent stages, and RAG answers. Each caller supplies named parts in a stable order. The builder logs part names, message counts, UTF-8 byte counts, estimated input-token counts, and dropped history count. It never logs prompt, history, user, tool, or passage text.

| Request | Ordered context parts |
|---|---|
| Direct chat | system prompt → history → current question |
| Agent planner | planner rules → available tool schemas → history → current question |
| Agent synthesis | assistant/synthesis rules → history → tool results → current question |
| RAG answer | RAG rules → history → numbered passages → current question |

The input budget is `LLM_CONTEXT_TOKENS - LLM_MAX_OUTPUT_TOKENS - LLM_CONTEXT_SAFETY_TOKENS`. The default safety reserve is 512 tokens. If context is too large, the builder drops the oldest history messages first. It never cuts a prompt, tool result, passage, or current question in the middle. If required sections still exceed the budget, it fails before Ollama with a safe `context_too_large` API error.

**Token measurement limit:** the project has no Qwen tokenizer. Before the call, per-part values are explicitly estimates: ASCII uses a four-character ratio and non-ASCII text uses a conservative UTF-8 byte fallback estimate. Ollama's `prompt_eval_count` is the actual whole-prompt count, available only after inference; it cannot currently be split across parts. The estimate is for budgeting, not a measured per-part token claim. Adding a model-matched local tokenizer or Ollama preflight endpoint should be a separate decision if exact per-part token counts become necessary.

## Memory policy

- Request history stays bounded by the existing API schemas (up to 20 turns/messages depending on endpoint); the planner keeps its latest six turns.
- Context assembly preserves recent history and drops the oldest turns only when the input budget requires it.
- Visitor-session persistence and its existing TTL/message limits are unchanged. Candidate profiles and applications remain relational data and are read through existing authorization-scoped tools.
- No generated summary memory was added. A model-generated summary would add another inference and could turn an incomplete summary into false evidence. If histories later need summaries, they must preserve provenance and be tested against the original turns.

## Validation and limits

Automated tests cover versioned prompt requirements, relational-tool versus RAG routing, context ordering, history trimming, required-context overflow, Unicode preservation, and metadata-only logs. They do not establish answer quality or prove actual per-part token counts. Retrieval/data freshness remains owned by the separate IIT/ISB data work. This phase does not change `qwen3:8b`, rerun SA-34, add services/dependencies, change database schema, or redesign the frontend/orchestrator.

## Follow-up boundaries

- Phase 2: output schemas, tool deadlines/error contracts, and agent failure safeguards.
- Phase 3: retrieval/answer/tool evaluation command and CI score subset; no repeat model comparison unless the user changes the selected model.
- Phase 4: request-ID propagation, stage metrics, readiness, operations and security runbook.
- Exact tokenizer-backed context budgets remain unverified and are not claimed by this phase.
