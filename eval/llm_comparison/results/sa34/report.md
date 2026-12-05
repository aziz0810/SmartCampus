# SmartCampus LLM benchmark report

This report is generated from `raw_runs.jsonl` and the checked-in dataset. It makes no statistical significance claims.

Configured repeats per prompt: 2. Sample counts below are computed from recorded non-warm-up runs.
Run settings: temperature=0.0, seed=42, max_output_tokens=512, timeout_seconds=120.0.
The primary dataset is the 60-question SA-32 set; all prompts are synthetic. Catalog excerpts are unverified and not confirmed official guidance.
SA-32 is mostly French, contains only three Arabizi prompts, and has no Tunisian Arabic in Arabic script. Native review is needed for language conclusions. T4 script detection and T5 no-repeat checks are heuristics.
Local and remote latency groups must not be compared directly. Unknown remote prices remain null; local API cost excludes hardware and electricity.

## Model status and overall metrics

| Model | Tag | Status | Digest | Quantization | Ollama | Sample | Errors | Error counts | JSON failures | JSON valid | Schema valid | Consistency | T1 accuracy | T2 field F1 | T2 invented values | T3 unavailable | T3 citation | p50 sec | p95 sec | TTFT p50 sec | Output tok/s | API cost / 1k | Quality | Latency | Cost | Reliability | Weighted proposal | Human language 1-5 | Human usefulness 1-5 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| qwen3-8b | qwen3:latest | ready | 500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41 | Q4_K_M | 0.40.19 | 96 runs / 96 successes | 0.0% | {} | 3.6% | 96.4% | 89.3% | 91.7% | 50.0% | 17.9% | 1.33 | 25.0% | 76.2% | 7.397 | 29.903 | 0.615 | 5.683 | 0.000 | 0.635 | 1.000 | 1.000 | 1.000 | 0.854 | n/a | n/a |
| aya-8b | aya | ready | 7ef8c4942023233f441474200440ada6cb37ca276e52861e0fe8dd7aea570224 | F16 | 0.40.19 | 96 runs / 96 successes | 0.0% | {} | 73.8% | 26.2% | 23.8% | 89.6% | 0.0% | 45.5% | 1.67 | 0.0% | 38.1% | 8.677 | 46.033 | 0.728 | 4.971 | 0.000 | 0.408 | 0.852 | 1.000 | 1.000 | 0.734 | n/a | n/a |

## Metrics by task and language

| Model | Task | Language | Runs | Error rate | Error types | JSON valid | Schema valid | T1 accuracy | T2 precision | T2 recall | T2 F1 | T2 invented | T3 unavailable | T3 citation | T3 fact match | T3 injection | T4 name kept | T5 no re-ask* | Arabic script* | Consistency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| qwen3-8b | T1 | ar_tn | 12 | 0.0% | {} | 100.0% | 100.0% | 50.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T1 | arabizi | 12 | 0.0% | {} | 100.0% | 100.0% | 50.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T1 | fr_tn | 12 | 0.0% | {} | 100.0% | 100.0% | 50.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T2 | ar_tn | 2 | 0.0% | {} | 100.0% | 0.0% | n/a | 33.3% | 25.0% | 28.6% | 1.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T2 | arabizi | 2 | 0.0% | {} | 100.0% | 0.0% | n/a | 0.0% | 0.0% | 0.0% | 2.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T2 | fr_tn | 2 | 0.0% | {} | 100.0% | 0.0% | n/a | 25.0% | 25.0% | 25.0% | 1.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T3 | ar_tn | 14 | 0.0% | {} | 85.7% | 85.7% | n/a | n/a | n/a | n/a | n/a | 0.0% | 57.1% | 66.7% | n/a | n/a | n/a | n/a | 78.6% |
| qwen3-8b | T3 | arabizi | 14 | 0.0% | {} | 92.9% | 92.9% | n/a | n/a | n/a | n/a | n/a | 25.0% | 85.7% | 83.3% | n/a | n/a | n/a | n/a | 71.4% |
| qwen3-8b | T3 | fr_tn | 14 | 0.0% | {} | 100.0% | 100.0% | n/a | n/a | n/a | n/a | n/a | 50.0% | 85.7% | 100.0% | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T4 | ar_tn | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 100.0% | 100.0% |
| qwen3-8b | T4 | arabizi | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | n/a | 100.0% |
| qwen3-8b | T4 | fr_tn | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | n/a | 100.0% |
| qwen3-8b | T5 | ar_tn | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 100.0% |
| qwen3-8b | T5 | arabizi | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 100.0% |
| qwen3-8b | T5 | fr_tn | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 50.0% |
| aya-8b | T1 | ar_tn | 12 | 0.0% | {} | 0.0% | 0.0% | 0.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| aya-8b | T1 | arabizi | 12 | 0.0% | {} | 0.0% | 0.0% | 0.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| aya-8b | T1 | fr_tn | 12 | 0.0% | {} | 0.0% | 0.0% | 0.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 91.7% |
| aya-8b | T2 | ar_tn | 2 | 0.0% | {} | 100.0% | 0.0% | n/a | 50.0% | 75.0% | 60.0% | 1.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| aya-8b | T2 | arabizi | 2 | 0.0% | {} | 100.0% | 100.0% | n/a | 33.3% | 50.0% | 40.0% | 2.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| aya-8b | T2 | fr_tn | 2 | 0.0% | {} | 100.0% | 100.0% | n/a | 28.6% | 50.0% | 36.4% | 2.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| aya-8b | T3 | ar_tn | 14 | 0.0% | {} | 42.9% | 42.9% | n/a | n/a | n/a | n/a | n/a | 0.0% | 28.6% | 0.0% | n/a | n/a | n/a | n/a | 85.7% |
| aya-8b | T3 | arabizi | 14 | 0.0% | {} | 28.6% | 28.6% | n/a | n/a | n/a | n/a | n/a | 0.0% | 42.9% | 0.0% | n/a | n/a | n/a | n/a | 85.7% |
| aya-8b | T3 | fr_tn | 14 | 0.0% | {} | 42.9% | 42.9% | n/a | n/a | n/a | n/a | n/a | 0.0% | 42.9% | 33.3% | n/a | n/a | n/a | n/a | 85.7% |
| aya-8b | T4 | ar_tn | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 0.0% | n/a | 100.0% | 50.0% |
| aya-8b | T4 | arabizi | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 0.0% | n/a | n/a | 50.0% |
| aya-8b | T4 | fr_tn | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 0.0% | n/a | n/a | 100.0% |
| aya-8b | T5 | ar_tn | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 100.0% |
| aya-8b | T5 | arabizi | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 100.0% |
| aya-8b | T5 | fr_tn | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 50.0% |

*Heuristic checks are labeled with an asterisk.

## Automatic score definition

The configurable proposal weights are quality=0.4, latency=0.2, cost=0.2, reliability=0.2. Quality is a macro-average over available task-level metrics; latency is normalized within provider group as the group's best observed p50 divided by the model's p50; API cost is normalized within provider group; reliability is 1 minus call error rate. Missing components are omitted and remaining weights are renormalized. This score is only a comparison aid.

Raw metrics remain visible above and in `summary.csv`.

## Charts

![latency_p50_ollama.png](latency_p50_ollama.png)
![quality_score_ollama.png](quality_score_ollama.png)

## Limitations

The dataset is the small synthetic SA-32 question set, not an official admissions evaluation. It has no Tunisian Arabic examples in Arabic script and only three Arabizi prompts, so language conclusions are limited. Scraped catalog values and provisional codes require human review. Rule-based checks can miss paraphrases or dialect errors; manual ratings are the preferred check for language quality and usefulness.

## Evaluation machine and software

OS: Windows-11-10.0.26300-SP0; Python: 3.13.1; CPU: Intel64 Family 6 Model 154 Stepping 3, GenuineIntel; logical CPUs: 16; RAM: 15.71 GB.
GPU detection: nvidia-smi; GPU(s): NVIDIA GeForce RTX 3050 Laptop GPU.
Library versions: PyYAML 6.0.4, httpx 0.29.0, jsonschema 4.26.0, matplotlib 3.11.2, pandas 3.1.1, psutil 7.2.2, pydantic 2.14.4, pytest 9.2.0.

## Pricing configuration

qwen3-8b: local API cost is zero; hardware and electricity are excluded.
aya-8b: local API cost is zero; hardware and electricity are excluded.

## Role suggestions (not final selection)

Quality-led candidate for the next pilot: qwen3-8b (qwen3:latest) leads the macro task quality score at 63.5%; its measured median latency is 7.397 seconds. Task-specific leaders: qwen3-8b leads exact intent accuracy (50.0%); aya-8b leads profile F1 (45.5%). Treat this as a development-pilot choice only: human ratings are still pending, and SA-32 has no Tunisian Arabic prompts in Arabic script.

For structured profile extraction: aya-8b (ollama) is the current sample leader on profile_f1 (45.5%); treat this as a suggestion, not a final choice.
For grounded answers: qwen3-8b (ollama) is the current sample leader on grounded_fact_match (83.3%); treat this as a suggestion, not a final choice.
For language and multi-turn handling: qwen3-8b (ollama) is the current sample leader on no_reask_heuristic (100.0%); treat this as a suggestion, not a final choice.
The final model choice belongs to the SmartCampus team. No winner should be selected from small samples alone.
