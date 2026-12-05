# SmartCampus SA-34 single-model validation report

This report is generated from `raw_runs.jsonl` and the checked-in dataset. It makes no statistical significance claims.

Configured repeats per prompt: 2. Sample counts below are computed from recorded non-warm-up runs.
Run settings: temperature=0.0, seed=42, max_output_tokens=512, timeout_seconds=120.0.
Dataset: SA-34 balanced dialect dataset (84 synthetic prompts). All prompts are synthetic, including the balanced supplements. Tunisian Arabic/Arabizi prompts still need native-speaker review; rule-based language, script and memory checks are heuristics. Catalog excerpts are unverified and not confirmed official guidance.
Local and remote latency groups must not be compared directly. Unknown remote prices remain null; local API cost excludes hardware and electricity.

## Model status and overall metrics

| Model | Tag | Status | Digest | Quantization | Ollama | Sample | Errors | Error counts | JSON failures | JSON valid | Schema valid | Consistency | T1 accuracy | T2 field F1 | T2 invented values | T3 unavailable | T3 citation | p50 sec | p95 sec | TTFT p50 sec | Output tok/s | API cost / 1k | Quality | Latency | Cost | Reliability | Weighted proposal | Human language 1-5 | Human usefulness 1-5 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| qwen3-8b | qwen3:8b | ready | 500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41 | Q4_K_M | 0.40.19 | 168 runs / 168 successes | 0.0% | {} | 1.9% | 98.1% | 98.1% | 92.3% | 50.0% | 55.7% | 1.17 | 20.8% | 76.2% | 4.875 | 11.692 | 0.825 | 8.640 | 0.000 | 0.744 | n/a | n/a | 1.000 | n/a | n/a | n/a |

## Metrics by task and language

| Model | Task | Language | Runs | Error rate | Error types | JSON valid | Schema valid | T1 accuracy | T2 precision | T2 recall | T2 F1 | T2 invented | T3 unavailable | T3 citation | T3 fact match | T3 injection | T4 name kept | T5 no re-ask* | Arabic script* | Consistency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| qwen3-8b | T1 | ar_tn | 12 | 0.0% | {} | 100.0% | 100.0% | 50.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T1 | arabizi | 12 | 0.0% | {} | 100.0% | 100.0% | 50.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T1 | fr_tn | 12 | 0.0% | {} | 100.0% | 100.0% | 50.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T2 | ar_tn | 10 | 0.0% | {} | 100.0% | 100.0% | n/a | 59.5% | 67.5% | 63.0% | 0.80 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 80.0% |
| qwen3-8b | T2 | arabizi | 10 | 0.0% | {} | 100.0% | 100.0% | n/a | 21.0% | 31.7% | 25.1% | 2.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T2 | fr_tn | 10 | 0.0% | {} | 100.0% | 100.0% | n/a | 74.5% | 85.0% | 79.0% | 0.70 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 90.0% |
| qwen3-8b | T3 | ar_tn | 14 | 0.0% | {} | 85.7% | 85.7% | n/a | n/a | n/a | n/a | n/a | 0.0% | 57.1% | 66.7% | n/a | n/a | n/a | n/a | 78.6% |
| qwen3-8b | T3 | arabizi | 14 | 0.0% | {} | 100.0% | 100.0% | n/a | n/a | n/a | n/a | n/a | 25.0% | 85.7% | 100.0% | n/a | n/a | n/a | n/a | 92.9% |
| qwen3-8b | T3 | fr_tn | 14 | 0.0% | {} | 100.0% | 100.0% | n/a | n/a | n/a | n/a | n/a | 37.5% | 85.7% | 100.0% | n/a | n/a | n/a | n/a | 85.7% |
| qwen3-8b | T4 | ar_tn | 10 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 100.0% | 90.0% |
| qwen3-8b | T4 | arabizi | 10 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | n/a | 100.0% |
| qwen3-8b | T4 | fr_tn | 10 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | n/a | 100.0% |
| qwen3-8b | T5 | ar_tn | 10 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 80.0% |
| qwen3-8b | T5 | arabizi | 10 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 100.0% |
| qwen3-8b | T5 | fr_tn | 10 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 90.0% |

*Heuristic checks are labeled with an asterisk.

## Automatic score definition

Only one model was configured, so relative latency, cost and weighted comparison scores are unavailable. The quality macro-average is descriptive for this run.

Raw metrics remain visible above and in `summary.csv`.

## Charts

![latency_p50_ollama.png](latency_p50_ollama.png)
![quality_score_ollama.png](quality_score_ollama.png)

## Limitations

SA-34 balanced dialect dataset (84 synthetic prompts) is not an official admissions evaluation. All prompts are synthetic, including the balanced supplements. Tunisian Arabic/Arabizi prompts still need native-speaker review; rule-based language, script and memory checks are heuristics. Scraped catalog values and provisional codes require human review. Rule-based checks can miss paraphrases or dialect errors; manual ratings are the preferred check for language quality and usefulness.

## Evaluation machine and software

OS: Windows-11-10.0.26300-SP0; Python: 3.13.1; CPU: Intel64 Family 6 Model 154 Stepping 3, GenuineIntel; logical CPUs: 16; RAM: 15.71 GB.
GPU detection: nvidia-smi; GPU(s): NVIDIA GeForce RTX 3050 Laptop GPU.
Library versions: PyYAML 6.0.4, httpx 0.29.0, jsonschema 4.26.0, matplotlib 3.11.2, pandas 3.1.1, psutil 7.2.2, pydantic 2.14.4, pytest 9.2.0.

## Pricing configuration

qwen3-8b: local API cost is zero; hardware and electricity are excluded.

## Evaluation conclusion

Single-model validation: qwen3-8b (qwen3:8b) recorded a macro task score of 74.4% and median latency of 4.875 seconds. These measurements describe this run; they cannot establish a cross-model winner.

Only one model was evaluated; cross-model role suggestions are not available.
The SmartCampus team selected the configured model. This single-model report does not compare it with alternatives.
