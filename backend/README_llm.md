# SA-36: FastAPI to Ollama chat

The API routes a stateless chat request to the configured Ollama models. Qwen is
the provisional primary and Aya is the failover target. One request returns one
model reply; both models are not run in parallel. Final model selection remains
with SA-34.

```mermaid
flowchart LR
    U[User] --> R[FastAPI router]
    R -->|primary| Q[Qwen 3]
    R -. availability or server failure .-> A[Aya]
```

The provider is configured by environment variables. The application does not
download models. In PowerShell, pull the selected tags yourself when ready:

```powershell
ollama pull qwen3:8b
ollama pull aya
```

The local Ollama server observed during implementation was version `0.40.18`.
It did not list either requested tag at that time, so `/health/llm` reports
unavailable until at least one configured model has been installed. The
configured Qwen tag sends Ollama's documented [`think: false` option](https://github.com/ollama/ollama/blob/main/docs/capabilities/thinking.mdx)
on `/api/chat`; returned `<think>...</think>` blocks are removed before any
reply is returned to the caller.

## Configuration

Copy `.env.example` to `.env` only if `.env` does not already exist. Keep
`.env` untracked. Common settings are:

| Variable | Default | Purpose |
| --- | --- | --- |
| `LLM_PROVIDER` | `ollama` | Provider implementation. |
| `LLM_MODEL` | `qwen3:8b` | Primary model; provisional until SA-34. |
| `LLM_FALLBACK_MODEL` | `aya` | Used for primary connection/server failures or a missing primary model. |
| `LLM_BASE_URL` | `http://localhost:11434` | Ollama base URL. `OLLAMA_BASE_URL` remains accepted for compatibility. |
| `LLM_CONNECT_TIMEOUT_SECONDS` | `5` | Connect timeout. |
| `LLM_TIMEOUT_SECONDS` | `120` | Total timeout for one model call. A timeout is not retried or failed over. |
| `LLM_MAX_OUTPUT_TOKENS` | `512` | Server-controlled output cap; hard maximum is 2048. |
| `LLM_TEMPERATURE` | `0.2` | Server-controlled sampling temperature. |
| `LLM_KEEP_ALIVE` | `10m` | How long Ollama keeps a model loaded after use. |
| `LLM_MAX_RETRIES` | `1` | Maximum retries for connection errors and upstream 5xx responses. |
| `LLM_CONCURRENCY_LIMIT` | `2` | Maximum simultaneous model calls. |
| `LLM_QUEUE_TIMEOUT_SECONDS` | `2` | Maximum time a request waits for a model slot. |
| `LLM_RATE_LIMIT_PER_MINUTE` | `0` | In-memory per-client limit; zero disables it for local development. |
| `LLM_WARMUP_ON_STARTUP` | `false` | Optionally load the primary model at startup. |
| `API_ACCESS_TOKEN` | empty | Optional temporary `X-API-Key`; must be at least 32 characters when set and is required outside development. |
| `LLM_API_KEY` | empty | Reserved secret setting; Ollama does not need a key. |
| `LOG_LLM_CONTENT` | `false` | Enable content logs only in development/test. Keep disabled outside local debugging. |

The client cannot choose model, temperature, or token limit. Empty access-token
values are treated as unset. Secrets use Pydantic `SecretStr`; the API never
logs or returns them. Do not put credentials in `LLM_BASE_URL`.
`API_ACCESS_TOKEN` is a temporary shared secret for trusted clients; never put
it in frontend JavaScript or a `NEXT_PUBLIC_` variable. A browser frontend
needs the project's authentication ticket or a server-side proxy.

## API

### `POST /api/v1/chat`

```json
{
  "message": "Quels sont les programmes disponibles ?",
  "history": [],
  "language_hint": "fr"
}
```

`message` is 1–2000 characters. `history` accepts at most 20 turns, each with a
`user` or `assistant` role and 1–2000 characters. The chat body is capped at
64 KiB. The client cannot supply a system or tool message. Optional
`language_hint` is `fr`, `ar-tn`, or `arabizi`.

Successful responses include `reply`, the actual `model` used (which may be
Aya after failover), `provider`, `request_id`, `latency_ms`, token usage, and
`grounded: false`. No conversation is persisted by this endpoint.

All chat errors use this shape, and `X-Request-ID` is returned on success and
error responses:

```json
{
  "error": {
    "code": "llm_unavailable",
    "message": "The language model service is unavailable.",
    "request_id": "..."
  }
}
```

| HTTP | Code | Meaning |
| --- | --- | --- |
| 401 | `unauthorized` | Optional shared API key is missing or invalid. |
| 422 | `validation_error` | Request fields or size limits are invalid. |
| 429 | `rate_limited` | Per-client or model-queue limit reached. |
| 500 | `internal_error` | Unexpected application error; details stay in server-side correlation only. |
| 502 | `llm_bad_response` | Malformed, empty, or invalid upstream response. |
| 503 | `llm_unavailable` | Ollama or configured models are unavailable. |
| 504 | `llm_timeout` | The model call exceeded its configured total timeout. |

Provider failures are mapped to fixed public messages. Upstream response bodies,
exception strings, headers, URL credentials, user messages, and model replies
are not included in error responses or normal logs. The only retry is one short
retry for connection failures or 5xx responses; then the router can use Aya.
Timeouts, malformed replies, and other upstream 4xx errors do not trigger
retries or failover. A missing configured model is treated as unavailable and
can use the fallback.

### `GET /health/llm`

Checks the Ollama tags endpoint and confirms that the primary model or fallback
is installed. It does not generate text. It returns `200` with the available
model, or a safe `503` error.

## Security and operational notes

- Security controls follow least disclosure and access-control principles:
  validated bounded input, optional constant-time API-key comparison, secret
  values from environment, no content logging by default, fixed error messages,
  request correlation IDs, bounded concurrency, and an optional client rate
  limit. These controls are not a claim of ISO certification.
- The built-in rate limiter is in-memory and per process. Use an API gateway or
  shared rate-limit store for multi-worker/production deployments; configure an
  `API_ACCESS_TOKEN` until the project's authentication ticket is integrated.
- The orientation prompt states that the assistant has no official IIT/ISB
  material. It must not invent programs, fees, deadlines, admission criteria,
  or admission outcomes. Replies remain `grounded: false` until RAG is added.
- Cold model loads may take longer. `keep_alive` reduces repeated unloads;
  optional startup warm-up is disabled by default.
- Structured logs include request ID, provider, model, status, latency, token
  counts, error code, and prompt version. Content logging is rejected outside
  development/test.

## Run and verify (PowerShell)

Run from the repository root. The backend environment used for this ticket is
Python 3.13.1; `httpx` is already listed in `backend/requirements.txt`.

```powershell
python --version
python -m pip install -r backend/requirements.txt
python -m uvicorn app.main:app --app-dir backend --reload
```

Check LLM health before sending a chat:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/llm
```

UTF-8 safe chat call with `Invoke-RestMethod` (works with Arabic script in
Windows PowerShell 5):

```powershell
$payload = @{
    message = "شنوة الاختصاصات المتوفرة؟"
    history = @()
    language_hint = "ar-tn"
} | ConvertTo-Json -Depth 5 -Compress
$bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($payload)
$headers = @{}
if ($env:API_ACCESS_TOKEN) { $headers["X-API-Key"] = $env:API_ACCESS_TOKEN }
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/chat" `
    -Method Post -Headers $headers `
    -ContentType "application/json; charset=utf-8" -Body $bodyBytes
```

The equivalent `curl.exe` call writes a UTF-8 JSON file without a BOM:

```powershell
$utf8Json = [System.Text.UTF8Encoding]::new($false)
[System.IO.File]::WriteAllText((Join-Path $env:TEMP "smartcampus-chat.json"), $payload, $utf8Json)
$curlArgs = @(
    "-sS", "-i", "-X", "POST", "http://127.0.0.1:8000/api/v1/chat",
    "-H", "Content-Type: application/json; charset=utf-8",
    "--data-binary", "@$env:TEMP\smartcampus-chat.json"
)
curl.exe @curlArgs
```

The `curl.exe` example is for local development without `API_ACCESS_TOKEN`.
When a token is enabled, use the `Invoke-RestMethod` example so the secret
stays in the PowerShell process rather than being passed to an external process.

To verify unavailable handling, close Ollama from the tray and call
`/health/llm` and `/api/v1/chat`; the health check returns 503 and chat returns
the `llm_unavailable` JSON error. Restart Ollama afterward.

To verify timeout handling, start the API with a deliberately tiny timeout in
its shell, then send a chat request:

```powershell
$env:LLM_TIMEOUT_SECONDS = "0.001"
python -m uvicorn app.main:app --app-dir backend
```

The chat response should be 504 with `llm_timeout`. Stop that API process and
start it again without the override to restore the normal timeout. Health is
checked before and after using `/health/llm`.

Run offline tests (the optional real-Ollama test is skipped unless opted in):

```powershell
python -m pytest backend/tests/llm backend/tests/test_visitor_api.py backend/tests/test_visitor_sessions.py -q
```

To opt into a real local inference test only when desired:

```powershell
$env:RUN_OLLAMA_INTEGRATION = "1"
python -m pytest backend/tests/llm/test_ollama_integration.py -m integration -q
```
