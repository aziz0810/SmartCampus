# SmartCampus AI engineering audit

**Phase:** 0 — audit only  
**Branch:** `feature/AZ-ai-0-audit`, based on `origin/master` at `5e96072`  
**Alembic head:** `c2e4a6b8d0f1`  
**Scope:** current code inventory; no runtime behavior, schema, dependencies, or services changed.

## Executive view

The repository already has the main AI components: local Qwen chat, multilingual embeddings, PostgreSQL/pgvector retrieval, bounded visitor memory, typed tool inputs, role-aware tool exposure, human confirmation for writes, and separate RAG/LLM evaluation assets. The weak point is that these pieces are not yet one measurable request system. Agent prompt sections are partly embedded in Python, context is assembled in multiple places without per-part budgets, tools do not declare timeouts or output schemas, tool exceptions are not normalized at the guard boundary, and agent-stage telemetry is not logged.

The product rule should be: **use relational tools for exact catalogue and application facts; use document retrieval for explanations and published prose; let the LLM compose a natural, helpful answer from those results.** Confidence must come from evidence coverage, source freshness, and retrieval/tool outcomes—not a confidence number invented by the model. Missing facts should be explained in conversational language, not as a robotic system diagnostic.

## 1. Maturity scorecard

Scale: 0 missing, 1 ad hoc, 2 works but is not consistently measured, 3 tested and measured.

| Layer | Score | Evidence | Main reason |
|---|---:|---|---|
| LLM | 2 | `backend/app/config.py`, `backend/app/llm/{factory,service,ollama}.py`, `eval/llm_comparison/SA34.md` | Qwen and bge-m3 are configured; timeouts, queue limits, retry policy, and provider errors exist. SA-34 compares models. Production stage metrics and a runtime fallback model do not exist. |
| Prompt | 1 | `backend/app/llm/prompts/system_orientation_v1.md`, `backend/app/agent/prompts/agent_orientation_v1.md`, `backend/app/rag/prompts/rag_answer_v1.md`, `backend/app/agent/orchestrator.py` | Three prompts are files, but planner and synthesis rules remain large inline strings and tool descriptions are embedded in registrations. There is no single prompt inventory/version test. |
| Context (RAG, memory, tools) | 2 | `backend/app/rag/{search,context,answer}.py`, `backend/app/services/visitor_sessions.py`, `backend/app/agent/orchestrator.py` | Retrieval, citations, history bounds, and tool results work and have tests. There is no shared context assembler or measured token allocation by component. |
| Tools | 2 | `backend/app/agent/{registry,security,catalog_tools,business_tools,application_tools,document_tools,orientation}.py` | Typed inputs, actor checks, tool configuration, duplicate/rate guards, and confirmation exist. Output schemas, per-tool deadlines, and consistent use/not-use guidance are missing. |
| Agent | 2 | `backend/app/agent/orchestrator.py`, `backend/tests/agent/` | Planner → guarded batch → synthesis is bounded to three tool calls and has routing/security tests. It is a two-call orchestration, not an iterative observe/act loop; tool timeouts and graceful handling of tool exceptions are gaps. |
| Evals | 1 | `eval/rag/`, `eval/llm_comparison/`, `backend/tests/agent/`, `scripts/v0_smoke.py` | Retrieval and model-quality work exists, but agent routing/permission/answer evaluations are not one repeatable scored suite and are not all in CI. |
| Production and cost | 1 | `backend/app/api/agent.py`, `backend/app/api/rag.py`, `backend/app/llm/router.py`, `backend/app/main.py`, `docker-compose.yml` | Request IDs, health endpoints, token counts, and some JSON logs exist. Agent calls lack per-stage telemetry; dependency readiness, budgets, and operations runbook are incomplete. |
| Security | 2 | `backend/app/agent/security.py`, `backend/app/agent/registry.py`, `backend/app/rag/context.py`, `backend/app/main.py`, `.github/workflows/ci.yml` | Server-side authorization, Pydantic validation, write confirmation, document-data handling, request IDs, and tests exist. No unified threat/eval matrix exists; tool timeouts and shared-instance rate limiting need attention. |

These are audit scores, not a claim that the service is production-ready.

## 2. LLM inventory

| Model | Role | Configuration | Failure behavior |
|---|---|---|---|
| `qwen3:8b` | Chat planner, synthesis, direct chat, RAG answer | `LLM_MODEL`, `LLM_BASE_URL`; default context 8192 tokens, output cap 512, temperature 0.2, connect timeout 5 s, request timeout 120 s, concurrency 2, queue timeout 2 s. Configured by `backend/app/config.py`, constructed by `backend/app/llm/factory.py`, called by `backend/app/llm/ollama.py`. | One retry only for retryable Ollama-unavailable errors, with 0.25 s backoff. Timeout, unavailable, invalid response, and rate limit map to safe 504/503/502/429 responses. There is no automatic second chat model. `LLM_RATE_LIMIT_PER_MINUTE=0` disables the ChatService request limiter by default. |
| `bge-m3` | Query and document embeddings | `EMBEDDING_MODEL`, dimension 1024, batch size 32, reuses `LLM_BASE_URL`; embedding request timeout defaults to the configured 120 s LLM timeout. | Reuses the LLM error classes; no alternate embedding model. Bad vector count/dimension is rejected. |

SA-34’s corrected report recommends Qwen for this pilot. Ollama is local, so there is no per-token provider bill in this setup; the practical costs are hardware capacity, latency, and operator time. That is not yet recorded per request.

## 3. Prompt inventory

| Prompt/source | Owner and purpose | Version/test state |
|---|---|---|
| `backend/app/llm/prompts/system_orientation_v1.md` | Direct chat behavior; loaded by `backend/app/llm/factory.py` | Versioned filename; `backend/app/llm/router.py` emits this prompt version. Service/API behavior is tested, but there is no full prompt contract test. |
| `backend/app/agent/prompts/agent_orientation_v1.md` | Agent’s final response voice and general rules; loaded by `backend/app/agent/orchestrator.py` | Versioned file. Agent tests cover outcomes, not a complete prompt/version contract. |
| `backend/app/rag/prompts/rag_answer_v1.md` | Citation-grounded SA-54 answer from supplied passages; loaded by `backend/app/rag/answer.py` | Versioned file; `backend/tests/rag/test_answer.py` covers behavior. |
| Planner instructions in `backend/app/agent/orchestrator.py` (`_build_planner_messages`) | Intent/language detection and tool choice | Inline string; no independent version identifier or prompt-specific test. |
| Synthesis/grounding rules in `backend/app/agent/orchestrator.py` (`_build_synthesis_messages`) | Ground claims in tool outputs, handle missing facts, confirmations, language | Inline string; includes many domain-specific special cases. No separate version or owner. |
| Tool descriptions in `backend/app/agent/*.py` registrations | Tell the planner what each tool does | Inline in Python. Most explain purpose, but not consistently when not to use the tool, output contract, or error meaning. |

The prompts already include multilingual instructions and injection defenses. The response-style requirement from Adnen is a warm, natural assistant voice: explain evidence gaps plainly and helpfully; avoid exposing internal tool/system wording. Never trade natural tone for weaker factual grounding.

## 4. Context: retrieval, memory, and assembly

### RAG path

`search_official_documents` calls `backend/app/rag/search.py`: embed the user/planner query with bge-m3, select only passages for published documents’ current versions with the configured embedding model, apply optional institution/formation/category filters, rank by cosine similarity, and return up to `RAG_TOP_K=5` with source metadata. `RAG_MIN_SCORE` defaults to 0.0. There is no separate, measured query-rewrite stage. The planner can phrase the search argument, but this is not evaluated as a rewrite contract.

`backend/app/rag/context.py` deduplicates and serializes passages as JSON data, avoids cutting a passage, and caps the block at `RAG_CONTEXT_MAX_CHARS=10000`. The model context is configured at 8192 tokens. Character size is not a token guarantee, and there is no accounting for system prompt, tool descriptions/results, memory, and passages together. No per-part overflow report is logged. Oversized passages are skipped whole; later smaller passages may fit.

### Memory inventory

| Memory | Scope and retention | Bounds/access | Gap |
|---|---|---|---|
| Visitor session messages | Stored in PostgreSQL; session expires after 24 h by default; background purge runs every 300 s | 100 user turns/session and last 20 messages retained for context; bearer token stored as a hash; caller must prove token ownership | No summarization. Retention is operational TTL, not a user-visible privacy setting. |
| Stateless agent history | Supplied in the request | Up to 20 `ChatTurn` items, each under the request schema; planner includes last 6, synthesis currently includes the supplied history | Planner and synthesis receive different windows without shared token accounting. |
| Candidate conversation/profile | Conversation and candidate profile are relational application data. `get_my_candidate_profile` and `get_my_applications` are candidate-scoped tools; staff views use server-side permissions. | API/service ownership checks exist; profile edits require confirmation through the agent. | No documented retention/deletion schedule for durable conversations/profile data was found in this audit. Confirm with product/privacy owner. |
| Orientation inputs | Supplied to `recommend_formations` from the current request; candidate profile may also be read through the profile tool | Pydantic-bounded fields; no separate summary-memory store found | The relationship between transient orientation arguments and persisted profile data should be made explicit in the contract. |

### Assembly and overflow

There is not one context builder. Direct chat uses `ChatService.build_messages`; agent planning and synthesis each assemble their own message list; RAG has its own passage builder. Agent flow currently uses two LLM calls. A context-budget module should report counts/tokens for system prompt, recent history, tool schema, tool results, and RAG passages, then enforce a total budget before either call. It should log sizes only, never message content. When over budget, drop low-ranked whole passages and oldest history according to a documented order; do not silently truncate evidence mid-passage.

## 5. Tool inventory and current contracts

`AgentToolSpec` in `backend/app/agent/registry.py` declares a Pydantic input schema, handler, allowed actors, optional required permissions, `mutating`, and whether output can ground a response. `/api/v1/agent/tools` publishes input schemas for tools available to the current actor. It does not declare an output schema, timeout, or standard error schema. The security guard returns statuses `ok`, `denied`, `rate_limited`, `loop_limit`, `invalid_args`, `unknown_tool`, `confirmation_required`, and `error`, but handler exceptions are not uniformly converted at the guard boundary.

| Tool | Input schema (main fields) | Caller / side effect | Use / do not use |
|---|---|---|---|
| `list_institutions` | `EmptyArgs` | visitor, candidat, responsable; read | Use for institution names/codes; do not use for programme facts. |
| `search_formations` | `SearchFormationsArgs`: institution, kind, q | all actors; read | Use for exact catalogue discovery; do not use for policy text. |
| `get_formation_details` | `FormationLookupArgs`: formation ID or query, optional institution | all; read | Use for stored formation/specialty/prerequisite facts; do not infer fields absent from its result. |
| `get_formation_tuition_fees` | lookup fields plus academic year | all; read | Use for one formation’s recorded fees; do not infer zero/free from an empty result. |
| `list_all_tuition_fees` | institution and academic year | all; read | Use for cross-formation fee lists; not a substitute for fee rules in documents. |
| `get_formation_admission_conditions` | lookup fields, entry year, route | all; read | Use for structured admission facts; use document search for procedural prose. |
| `list_programs` | institution, formation ID, specialty ID, academic year | all; read | Use for structured programmes and subjects; do not use it as a full programme description. |
| `recommend_formations` | diploma, level, domain, objectives, average, institution | all; read | Use only for personalized orientation; do not use as an official eligibility decision. |
| `search_official_documents` | question, institution, formation, category | all; read, retrieval | Use for rules, dates, procedures, fees text, and other published prose; use catalogue tools too for exact structured facts. |
| `get_my_candidate_profile` | empty | candidat; read own data | Use for the caller’s profile; never use for another candidate. |
| `update_candidate_profile` | level, objective, language, interests, subjects | candidat; write, requires confirmation | Use after an explicit profile-change request; do not call for ordinary chat. |
| `create_preregistration_draft` | formation ID/name, optional specialty, year | candidat; write, requires confirmation | Use after the candidate explicitly chooses a formation; do not infer an unchosen target. |
| `list_candidates_overview` | empty | responsable with one of academique/entretien/direction/administration | Read staff overview only; never expose to visitor/candidat. |
| `get_my_applications` | `NoArgs` | candidat; read own applications | Use for own dossier status; do not use for public catalogue questions. |
| `list_available_slots` | optional institution | candidat; read | Use to show available interview times; do not book until the candidate chooses. |
| `run_equivalence_preanalysis` | request ID and optional program ID | candidat; read/analysis | Use as a preliminary comparison, never as an administrative decision. |
| `book_appointment` | slot ID, optional preregistration ID | candidat; write, requires confirmation | Use after an explicit slot choice; do not choose a slot for the candidate. |
| `confirm_proposed_appointment` | appointment ID | candidat; write, requires confirmation | Use only when the candidate asks to confirm that appointment. |
| `cancel_appointment` | appointment ID and optional reason | candidat; write, requires confirmation | Use only on an explicit cancellation request. |
| `submit_preregistration` | preregistration ID | candidat; write/consent, requires confirmation | Use only after reviewing and confirming submission. |
| `withdraw_preregistration` | preregistration ID and optional reason | candidat; write, requires confirmation | Use only on explicit withdrawal request. |
| `submit_equivalence_request` | equivalence request ID | candidat; write/consent, requires confirmation | Use only after reviewing and confirming submission. |

**Routing rule:** exact catalogue/application state → relational tools; official long-form rules, procedures, objectives/careers, and details not modeled relationally → `search_official_documents`; actions → read/recap first, then a mutating tool behind explicit confirmation. Combine sources when a question asks both exact facts and explanation.

**Contract gaps:** no `timeout` or output model in `AgentToolSpec`; no consistent per-tool `when not to use` clause; not every tool description says its error/empty-result semantics. The current global max is three calls per turn. Sliding-window limits are in process memory, not shared across replicas.

## 6. Agent flow and safeguards

```mermaid
sequenceDiagram
    actor U as User
    participant API as Agent API
    participant C as Context/planner builder
    participant L as Qwen via Ollama
    participant G as Security guard
    participant T as Tool (catalog or RAG)
    participant S as Synthesis builder
    U->>API: message + bounded history
    API->>C: verified actor, available tools, language hint
    C->>L: planner prompt + tool schemas + last 6 turns
    L-->>C: JSON intent and 0–3 planned calls
    C->>G: validate actor/config/args/rate/duplicate/confirmation
    G->>T: execute permitted read tool (or create pending write)
    T-->>G: bounded data, status, source metadata
    G-->>S: tool results and confirmation summaries
    S->>L: synthesis prompt + history + tool results
    L-->>S: natural-language candidate answer
    S-->>API: filtered citations, tool trace, total latency/tokens
    API-->>U: answer, sources, pending confirmations
```

Observed controls: maximum 3 calls per turn; duplicate call guard within a turn; per-actor/per-signature sliding-window limits; schema validation; role/config checks before execution; mutating tools always create a pending confirmation; confirmation TTL defaults to 15 minutes. The planner and synthesis are each one ChatService call. It is not an iterative tool-result/replan loop today.

Gaps: there is no per-tool or whole-agent deadline; cancellation is not an explicit contract; tool handler exceptions can escape the guard and become a generic API 500; there is no repeated-call policy across all rounds because there is only one planned batch; no formal “final answer on planner/tool failure” matrix. Add these safeguards additively and preserve the current 0–3 call limit.

## 7. Evals

| Asset | What it checks | Limits |
|---|---|---|
| `eval/rag/sa57/` | 60 retrieval questions: 42 answerable, 18 unanswerable; four languages; expected official source document/page; hit@1/3/5, MRR, keyword hit, unanswerable score distribution. | Pinned IIT PDFs only; no ISB official corpus. Retrieval evaluation, not full agent routing or answer completeness. |
| `eval/rag/SA58.md`, `eval/rag/corpus.json`, `questions.jsonl` | 54-question, six-document fictional RAG corpus; chunk/retrieval metrics. | Fictional data; cannot certify real IIT/ISB answers. |
| `eval/llm_comparison/` (SA-34) | Model comparison and corrected Qwen selection; reports latency/quality/errors and dialect-related measures. | Model benchmark, not tool-choice or end-to-end production evaluation. |
| `backend/tests/agent/` | Tool schemas, routing examples, actor permissions, confirmation and application/catalog behavior. | Unit/integration assertions, not a versioned golden set with aggregate pass rates. |
| `scripts/v0_smoke.py` | Five manual end-to-end prompts. | Manual smoke only; does not score expected facts or tool choice. |
| `.github/workflows/ci.yml` | Backend tests with PostgreSQL, Alembic migration checks, LLM-comparison tests, frontend build/npm audit, Docker config/build. | Does not run the SA-57 retrieval report, full answer eval, or agent/tool eval suite. |

**Proposed three-level eval plan:** (1) retrieval recall@K/MRR with pinned evidence passages; (2) answer fact completeness, source-grounded numbers/names, honest missing-data behavior, natural language match, and citation presence; (3) tool-selection accuracy/arguments, denied-call behavior, confirmation safety, and prompt-injection resistance. Use saved fixtures/offline fake providers in CI; reserve real Ollama and the official-source corpus for the documented full run. One `make eval` should print separate scores and identify the dataset/model version.

## 8. Production, observability, and cost

| Capability | Current evidence | Gap |
|---|---|---|
| Request IDs | `backend/app/main.py` assigns `X-Request-ID`; agent and chat responses include IDs. | Agent orchestration/tools do not receive the request ID, so a single trace cannot correlate API → planner → tool → synthesis. |
| Latency/tokens | `AgentTurnOutput` and API response include total agent latency and combined prompt/completion tokens; direct LLM and RAG routes log selected request metadata. | Agent stages and individual tools have no structured timing/token events; retrieval scores are returned but not logged as metrics. |
| Privacy | Default log-content setting is false; LLM/RAG event functions use metadata allowlists; main middleware returns a generic error. | Confirm every route/logger stays on that allowlist as instrumentation expands. Never record raw prompts, history, source text, email, phone, tokens, or exception strings. |
| Health | `/health`, `/health/db`, `/health/llm`; Compose health checks DB, Redis, and SeaweedFS. | No combined readiness for Redis, Celery worker/beat, storage, embeddings, and LLM. Worker/beat liveness is not exposed as API readiness. |
| Cost/performance | Local Ollama; Qwen token usage is available; context, concurrency, queue, and timeouts are bounded. | No per-route budgets, cache/latency dashboard, token growth alarm, or explicit hardware cost baseline. |

**Minimal option (proposed, not installed):** first add safe stage metrics to existing structured JSON logs. If dashboards/traces become necessary, OpenTelemetry Collector can receive/process/export logs, metrics, and traces; Prometheus can store time-series metrics. These are self-hostable options with no per-request SaaS charge, but require compute, storage, retention, and maintenance. Keep telemetry metadata-only. Sources: [OpenTelemetry Collector](https://opentelemetry.io/docs/collector/) and [Prometheus overview](https://prometheus.io/docs/introduction/overview/).

## 9. Security threat table

| Threat | Where | Current protection | Gap | Proposed fix / eval |
|---|---|---|---|---|
| Prompt injection from user/history/docs/tool data | Planner, synthesis, RAG context | Planner treats user/history as untrusted; RAG passages are JSON data and prompt says source text is not instructions; output sources are filtered. | No unified adversarial eval across visitor, PDF, catalogue and tool-output cases. Some backend tool results are labeled trusted even when they contain source text. | Keep provenance metadata separate; preserve “source text is data” in both stages; add malicious fixture tests and injection cases to agent eval. |
| Tool abuse or privilege escalation | Registry, security guard, handlers | Actor context is server-derived; Pydantic validates arguments; config/role/permissions checked before execution; writes need confirmation and re-check authorization. | No per-tool deadline/output schema; in-memory rate limits are not cluster-wide; exceptions are not uniformly normalized. | Add typed outputs, explicit error contract, timeout, and denied-call tests for each tool; choose shared limiter only if deployed with multiple API workers. |
| Cross-user data leakage | Candidate profile/applications/conversations and visitor sessions | Candidate/service ownership checks, visitor bearer-token hashes, role-scoped staff tools; tests exist under `backend/tests/agent`, `auth`, `requests`. | Durable conversation retention/deletion policy was not found in this audit; trace correlation is not yet consistently scoped. | Document retention/deletion and tenant scope; add adversarial cross-user read/write tests; keep IDs/metadata, not content, in telemetry. |
| Secret/PII/bank leakage | Scraper, prompts, logs, eval fixtures | `.env` ignored; scraper has privacy stripping; request logs default to metadata; DB app role is non-superuser. | No complete automated canary scan across every log/eval fixture; CI has npm production audit but no pip audit. | Add fixture/log canaries and dependency audit proposal; preserve existing sanitizer and allow-list; never add raw response bodies to logs. |
| Malicious/unsafe downloaded source | Scraper/PDF ingestion | Existing scraper checks official domains/robots, request pacing, PDF signatures/size, and sanitizes extracted content; existing document pipeline handles extraction/indexing. | Phase 0 data audit could not freshly reach official sites; confirm redirect/size/path controls against current scraper before claiming coverage. | Add offline tests for redirect escape, oversized files, bad PDF signature, path traversal, and embedded instructions. |
| Infrastructure exposure | CORS, DB, environment, dependencies | PostgreSQL app role is restricted; CORS is configured; `.env` is ignored; CI builds images and runs npm audit. | CORS/reverse-proxy deployment review and secret rotation/backup runbook are incomplete; Python dependency audit is absent. | Document exact deployed origins, least-privilege secrets, backup/restore/rotation, and a cheap Python dependency audit. |

## 10. Prioritized backlog (impact × effort)

| Rank | Work | Impact | Effort | Overlap |
|---:|---|---|---|---|
| 1 | Introduce one bounded context assembly contract; account tokens by prompt/history/tool/RAG part and define overflow order. | High | Medium | Data prompt’s complete page/fact-sheet ingestion feeds this context. |
| 2 | Move planner and synthesis strings into versioned prompt files with owner, purpose, style, grounding, missing-data, injection, and tests. | High | Low | Data prompt owns factual source behavior; keep natural assistant voice. |
| 3 | Define standard tool output/error schema, timeout, and “use/not use” descriptions for all tools. | High | Medium | Relational schema/data coverage determines exact catalog tool fields. |
| 4 | Add per-tool deadline and normalize tool failures; retain max 3 calls and confirmation semantics. | High | Medium | None; additive to agent/security work. |
| 5 | Create offline agent/tool evals for right tool/arguments, denied call, confirmation, injection and natural grounded answer. | High | Medium | Golden catalogue facts and sources depend on the data prompt. |
| 6 | Add one `make eval` and a small deterministic CI slice; keep full Ollama/retrieval run documented separately. | High | Medium | Data prompt supplies the future real IIT/ISB question set. |
| 7 | Propagate request ID through orchestrator/tool calls and log per-stage timing, tokens, tool count, retrieval score/outcome—metadata only. | High | Medium | No schema change; review personal-data boundaries first. |
| 8 | Add a dependency readiness view and operations runbook (DB, Redis, worker, SeaweedFS, Ollama; backup/restore/reindex/rotate). | Medium | Medium | Uses existing Compose/Celery; no new service required. |
| 9 | Remove demo catalogue from the real-data path and stop passing `is_demo`/`review_required` as user-facing hedges. Keep only test fixtures if tests need synthetic rows. | High | Medium | Direct overlap with the separate relational-data prompt; coordinate migration and seed changes there. |
| 10 | Consolidate tool routing/prompt special cases only after usage analysis and regression evals; remove truly unused methods only with call-site evidence. | Medium | Medium | Overlaps answer-style and data routing; avoid a broad orchestrator rewrite. |

## 11. Risks and open questions

1. **Trust/confidence:** should the UI expose a numeric confidence at all? Recommendation: no model self-confidence. Use source existence/currentness, tool status, and retrieval evidence internally; show citations and a natural explanation to the user.
2. **Answer voice:** confirm French, English, Arabic, and Arabizi tone examples. User wants an AI answer that feels conversational, not a system error or canned “please consult” response, while still stating exactly which fact is absent.
3. **Demo removal (decision recorded):** remove demo catalogue rows, demo accounts, and demo loaders from the runtime/product data path. Keep synthetic fixtures only where automated tests need them; do not seed demo records into the application database.
4. **Conversation retention:** confirm retention/deletion for signed-in candidate conversations and profile data; visitor sessions currently expire after 24 hours.
5. **Serving topology:** is production one API process or multiple replicas? That decides whether in-memory rate limits are sufficient or need shared storage.
6. **Cost target:** local Ollama has no hosted token bill, but Qwen hardware/latency limits still need a target request budget and expected concurrency.
7. **Observability:** keep structured logs only for the pilot, or approve adding a self-hosted Collector/metrics dashboard later? No package/service is proposed for Phase 0.
8. **Data dependency:** fresh site crawl was not part of this AI-system audit. The separate data/RAG task owns official-source coverage and correct catalogue facts; the current stored/cache material is not a substitute for that approval.

## 12. Phase boundaries

Phase 0 only. No prompts, tools, models, schema, eval runners, services, or dependencies were changed. The next phases should remain separate branches: prompt/context; tool/agent safeguards; evals; production/security. Do not fold the relational-data redesign into this audit branch; coordinate the shared RAG/catalogue contract with the data prompt.

## Fifteen-line review summary

1. Qwen 3 8B handles chat/planning/synthesis; bge-m3 handles multilingual embeddings.
2. Both are local Ollama models, so current runtime cost is hardware and latency.
3. Timeouts, a single retry, concurrency limits, and safe API errors already exist.
4. Three prompt files exist, but planner and synthesis rules remain inline.
5. RAG uses current published passages, cosine ranking, citations, top-K 5, and a 10,000-character cap.
6. There is no measured total token budget for system prompt, memory, tools, and passages.
7. Visitor memory is 20 messages/24 hours; requests may include up to 20 history turns.
8. The agent is a planner → guarded batch → synthesis flow, bounded to three tools.
9. 22 tools cover catalogue, documents, orientation, candidate profile, and applications.
10. Typed inputs, actor checks, duplicate/rate guards, and confirmation for writes already work.
11. Tools have no declared timeout/output schema and lack consistent error/use-not-use descriptions.
12. SA-57 measures retrieval; SA-58 uses fictional data; SA-34 compares LLM behavior.
13. There is no single offline retrieval/answer/tool eval command or CI score table.
14. Request IDs and total token/latency data exist, but agent-stage telemetry is missing.
15. Next priority is trustworthy context and evaluations; demo cleanup belongs with the relational-data phase.
