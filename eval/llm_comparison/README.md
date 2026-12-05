# SmartCampus LLM comparison

This benchmark compares local Ollama models on synthetic orientation-assistant
datasets: the 60-question SA-32 set and the balanced 84-question SA-34 dialect set. Catalog excerpts come from
`backend/seed/iit_scraped_catalog.json`; the scrape is unverified, and excerpts
are explicitly labeled as synthetic benchmark context rather than confirmed
official guidance. Tunisian Arabic and Arabizi rows require native review.

## Install and build the benchmark

Use Python 3.13 (or a compatible Python) and install the isolated benchmark requirements:

```powershell
python -m venv eval\llm_comparison\.venv-llm
.\eval\llm_comparison\.venv-llm\Scripts\Activate.ps1
python -m pip install -r eval/llm_comparison/requirements.txt
python -m dataset.build_starter
```

The checked-in model list is in `models.yaml`. It includes `phi3`, `gemma2:2b`,
`llama3.2`, `mistral`, and the locally installed `qwen3:latest` tag. The model
specs, exact tag, digest, and quantization are
recorded from the running Ollama server at benchmark time. No weights are
downloaded automatically. Install a tag with `ollama pull <tag>` before running
it; Ollama must be reachable at `OLLAMA_BASE_URL` (default
`http://localhost:11434`).

## Run

From the repository root, run the corrected SA-34 validation for the selected
backend model, Qwen3 8B, on the balanced dialect dataset:

```powershell
python -m eval.llm_comparison.run --models models_sa34.yaml --dataset dataset/sa34_dialect_balanced.jsonl --results-dir eval/llm_comparison/results/sa34
```

The path resolver accepts paths relative to the repository root or this
directory. The command above runs Qwen3 8B on every prompt. SA-34 records
single-model behavior and does not compare or route between models. For a
three-prompt smoke run, add `--limit-prompts 3 --model qwen3-8b`.
Defaults are two sequential repeats, temperature 0,
seed 42 where supported, 512 max output tokens, and a 120-second timeout. Each
local model receives one recorded warm-up excluded from summary metrics. The
runner never downloads models and never logs API keys. The SA-34 set contains
five prompts per language style for T2, T4, and T5; all dialect prompts remain
flagged for native-speaker review.

`--max-tokens` and `--timeout` can override output size and the strict
wall-clock per-call timeout. T2 prompts specify the expected JSON value types,
and the scorer accepts JSON objects wrapped in a Markdown JSON code fence.
Set `$env:RESULTS_DIR` to a path outside OneDrive when desired; it is used as
the default output location. Raw JSONL appends flush each record and retry
briefly on Windows `PermissionError`. Models run one at a time and are unloaded
after each model's batch. Qwen3 uses Ollama's documented `think: false` request
flag; its raw output and separate thinking field are retained, with thinking
excluded from scoring.

Missing tags are recorded as `not_installed` in `results/run_metadata.json`;
the report will not fabricate model responses or scores. Reruns resume from
completed `(model, prompt, repeat)` rows in `results/raw_runs.jsonl`.

## Outputs and review

- `results/raw_runs.jsonl`: every warm-up and call, including failed calls.
- `results/summary.csv`: metrics by model, task, and language style.
- `results/report.md`: raw metrics, proposal score, limitations, charts, and
  role suggestions. It makes no significance claims.
- `results/report.html`: browser-readable report with metrics, model metadata,
  charts, and limitations.
- `results/human_review_blind.csv`: shuffled sample with model IDs hidden.
- `results/human_review_key.json`: local key used to merge ratings; ignored by
  Git. Do not give this file to blind raters.

Fill the two 1-5 rating columns, then merge the ratings:

```powershell
python -m eval.llm_comparison.run --merge-human eval/llm_comparison/results/human_review_blind.csv
```

See `human_rating_rubric.md` for the short rating guide. Human scores are
reported separately and are not part of the default weighted score. The
optional LLM judge is off.

Open `results/report.html` in a browser after a completed run. The HTML links to
the CSV and raw JSONL and references the generated charts by relative path.

## Scoring notes

T1 is exact intent-label accuracy. T2 reports strict JSON validity, schema
validity, and field-level precision/recall/F1; non-null values where the gold
profile is null count as invented-value false positives. T3 reports correct
unavailable answers, exact source-ID citations for answerable items, required
fact presence, and a rule-based injection check. T4 exact-name preservation
and Arabic-script detection, and T5 fact recall/no-reask checks, are labeled
heuristics. Cost is null for remote providers until a verified price, source,
and date are configured; local API cost is zero, excluding hardware and power.

Latency and weighted scores are normalized only within provider type. Local
hardware latency is not compared directly to remote network latency. Meta
support is deferred until its official endpoint, authentication, model IDs, and
price details are supplied or verified from official documentation.
