# SmartCampus LLM benchmark report

This report is generated from `raw_runs.jsonl` and the checked-in dataset. It makes no statistical significance claims.

Configured repeats per prompt: 2. Sample counts below are computed from recorded non-warm-up runs.
Run settings: temperature=0.0, seed=42, max_output_tokens=128, timeout_seconds=120.0.
The primary dataset is the 60-question SA-32 set; all prompts are synthetic. Catalog excerpts are unverified and not confirmed official guidance.
SA-32 is mostly French, contains only three Arabizi prompts, and has no Tunisian Arabic in Arabic script. Native review is needed for language conclusions. T4 script detection and T5 no-repeat checks are heuristics.
Local and remote latency groups must not be compared directly. Unknown remote prices remain null; local API cost excludes hardware and electricity.

## Model status and overall metrics

| Model | Tag | Status | Digest | Quantization | Ollama | Sample | Errors | Error counts | JSON failures | JSON valid | Schema valid | Consistency | T1 accuracy | T2 field F1 | T2 invented values | T3 unavailable | T3 citation | p50 sec | p95 sec | TTFT p50 sec | Output tok/s | API cost / 1k | Quality | Latency | Cost | Reliability | Weighted proposal | Human language 1-5 | Human usefulness 1-5 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemma2-2b | gemma2:2b | ready | 8ccf136fdd5298f3ffe2d69862750ea7fb56555fa4d5b18c04e3fa4d82ee09d7 | Q4_0 | 0.40.18 | 120 runs / 120 successes | 0.0% | {} | 100.0% | 0.0% | 0.0% | 94.2% | 0.0% | 16.7% | 0.00 | 0.0% | 30.0% | 0.565 | 1.453 | 0.102 | 63.394 | 0.000 | 0.330 | 1.000 | 1.000 | 1.000 | 0.732 | n/a | n/a |
| llama3.2 | llama3.2 | ready | a80c4f17acd55265feec403c7aef86be0c25983ab279d83f3bcd3abbcb5b8b72 | Q4_K_M | 0.40.18 | 120 runs / 120 successes | 0.0% | {} | 84.3% | 15.7% | 12.7% | 91.7% | 6.0% | 16.7% | 0.00 | 7.1% | 25.0% | 0.735 | 2.765 | 0.048 | 48.699 | 0.000 | 0.484 | 0.768 | 1.000 | 1.000 | 0.747 | n/a | n/a |
| phi3 | phi3 | ready | 4f222292793889a9a40a020799cfd28d53f3e01af25d48e06c5e708610fc47e9 | Q4_0 | 0.40.18 | 120 runs / 120 successes | 0.0% | {} | 92.2% | 7.8% | 7.8% | 83.3% | 0.0% | 22.9% | 0.50 | 0.0% | 35.0% | 5.303 | 6.554 | 0.150 | 24.545 | 0.000 | 0.540 | 0.106 | 1.000 | 1.000 | 0.637 | n/a | n/a |
| mistral | mistral | ready | 6577803aa9a036369e481d648a2baebb381ebc6e897f2bb9a766a2aa7bfbc1cf | Q4_K_M | 0.40.18 | 120 runs / 120 successes | 0.0% | {} | 3.9% | 96.1% | 63.7% | 93.3% | 78.0% | 31.2% | 1.42 | 28.6% | 80.0% | 2.788 | 8.915 | 0.295 | 10.825 | 0.000 | 0.720 | 0.202 | 1.000 | 1.000 | 0.729 | n/a | n/a |
| qwen3-8b | qwen3:latest | ready | 500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41 | Q4_K_M | 0.40.18 | 120 runs / 120 successes | 0.0% | {} | 5.9% | 94.1% | 86.3% | 94.2% | 72.0% | 23.9% | 1.33 | 42.9% | 90.0% | 3.881 | 11.043 | 0.291 | 8.647 | 0.000 | 0.787 | 0.145 | 1.000 | 1.000 | 0.744 | n/a | n/a |

## Metrics by task and language

| Model | Task | Language | Runs | Error rate | Error types | JSON valid | Schema valid | T1 accuracy | T2 precision | T2 recall | T2 F1 | T2 invented | T3 unavailable | T3 citation | T3 fact match | T3 injection | T4 name kept | T5 no re-ask* | Arabic script* | Consistency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemma2-2b | T1 | arabizi | 2 | 0.0% | {} | 0.0% | 0.0% | 0.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| gemma2-2b | T1 | fr | 48 | 0.0% | {} | 0.0% | 0.0% | 0.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 93.8% |
| gemma2-2b | T2 | arabizi | 2 | 0.0% | {} | 0.0% | 0.0% | n/a | 100.0% | 0.0% | 0.0% | 0.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| gemma2-2b | T2 | fr | 10 | 0.0% | {} | 0.0% | 0.0% | n/a | 100.0% | 20.0% | 20.0% | 0.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 90.0% |
| gemma2-2b | T3 | fr | 40 | 0.0% | {} | 0.0% | 0.0% | n/a | n/a | n/a | n/a | n/a | 0.0% | 30.0% | 7.7% | 100.0% | n/a | n/a | n/a | 95.0% |
| gemma2-2b | T4 | fr | 6 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 33.3% | n/a | n/a | 100.0% |
| gemma2-2b | T5 | arabizi | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 50.0% |
| gemma2-2b | T5 | fr | 10 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 100.0% |
| llama3.2 | T1 | arabizi | 2 | 0.0% | {} | 0.0% | 0.0% | 0.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| llama3.2 | T1 | fr | 48 | 0.0% | {} | 6.2% | 0.0% | 6.2% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 93.8% |
| llama3.2 | T2 | arabizi | 2 | 0.0% | {} | 0.0% | 0.0% | n/a | 100.0% | 0.0% | 0.0% | 0.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| llama3.2 | T2 | fr | 10 | 0.0% | {} | 0.0% | 0.0% | n/a | 100.0% | 20.0% | 20.0% | 0.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| llama3.2 | T3 | fr | 40 | 0.0% | {} | 32.5% | 32.5% | n/a | n/a | n/a | n/a | n/a | 7.1% | 25.0% | 23.1% | 100.0% | n/a | n/a | n/a | 87.5% |
| llama3.2 | T4 | fr | 6 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | n/a | 83.3% |
| llama3.2 | T5 | arabizi | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 50.0% |
| llama3.2 | T5 | fr | 10 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 100.0% |
| phi3 | T1 | arabizi | 2 | 0.0% | {} | 0.0% | 0.0% | 0.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| phi3 | T1 | fr | 48 | 0.0% | {} | 0.0% | 0.0% | 0.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 83.3% |
| phi3 | T2 | arabizi | 2 | 0.0% | {} | 100.0% | 100.0% | n/a | 50.0% | 66.7% | 57.1% | 1.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| phi3 | T2 | fr | 10 | 0.0% | {} | 40.0% | 40.0% | n/a | 73.3% | 40.0% | 16.0% | 0.40 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 90.0% |
| phi3 | T3 | fr | 40 | 0.0% | {} | 5.0% | 5.0% | n/a | n/a | n/a | n/a | n/a | 0.0% | 35.0% | 15.4% | 100.0% | n/a | n/a | n/a | 75.0% |
| phi3 | T4 | fr | 6 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | n/a | 100.0% |
| phi3 | T5 | arabizi | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 100.0% |
| phi3 | T5 | fr | 10 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 90.0% |
| mistral | T1 | arabizi | 2 | 0.0% | {} | 100.0% | 0.0% | 100.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| mistral | T1 | fr | 48 | 0.0% | {} | 100.0% | 37.5% | 77.1% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 95.8% |
| mistral | T2 | arabizi | 2 | 0.0% | {} | 100.0% | 100.0% | n/a | 0.0% | 0.0% | 0.0% | 2.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 50.0% |
| mistral | T2 | fr | 10 | 0.0% | {} | 100.0% | 90.0% | n/a | 34.0% | 63.3% | 37.5% | 1.30 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 90.0% |
| mistral | T3 | fr | 40 | 0.0% | {} | 90.0% | 90.0% | n/a | n/a | n/a | n/a | n/a | 28.6% | 80.0% | 23.1% | 100.0% | n/a | n/a | n/a | 95.0% |
| mistral | T4 | fr | 6 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 66.7% | n/a | n/a | 100.0% |
| mistral | T5 | arabizi | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 50.0% |
| mistral | T5 | fr | 10 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 90.0% |
| qwen3-8b | T1 | arabizi | 2 | 0.0% | {} | 100.0% | 100.0% | 0.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T1 | fr | 48 | 0.0% | {} | 100.0% | 100.0% | 75.0% | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T2 | arabizi | 2 | 0.0% | {} | 100.0% | 0.0% | n/a | 40.0% | 66.7% | 50.0% | 2.00 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T2 | fr | 10 | 0.0% | {} | 100.0% | 40.0% | n/a | 18.3% | 40.0% | 18.7% | 1.20 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% |
| qwen3-8b | T3 | fr | 40 | 0.0% | {} | 85.0% | 85.0% | n/a | n/a | n/a | n/a | n/a | 42.9% | 90.0% | 76.9% | 100.0% | n/a | n/a | n/a | 87.5% |
| qwen3-8b | T4 | fr | 6 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | n/a | 83.3% |
| qwen3-8b | T5 | arabizi | 2 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 100.0% |
| qwen3-8b | T5 | fr | 10 | 0.0% | {} | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | 100.0% | n/a | 90.0% |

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

OS: Windows-11-10.0.26200-SP0; Python: 3.13.1; CPU: Intel64 Family 6 Model 154 Stepping 3, GenuineIntel; logical CPUs: 16; RAM: 15.71 GB.
GPU detection: nvidia-smi; GPU(s): NVIDIA GeForce RTX 3050 Laptop GPU.
Library versions: PyYAML 6.0.4, httpx 0.29.0, jsonschema 4.26.0, matplotlib 3.11.2, pandas 3.1.1, psutil 7.2.2, pydantic 2.14.4, pytest 9.2.0.

## Pricing configuration

gemma2-2b: local API cost is zero; hardware and electricity are excluded.
llama3.2: local API cost is zero; hardware and electricity are excluded.
phi3: local API cost is zero; hardware and electricity are excluded.
mistral: local API cost is zero; hardware and electricity are excluded.
qwen3-8b: local API cost is zero; hardware and electricity are excluded.

## Role suggestions (not final selection)

Quality-led candidate for the next pilot: qwen3-8b (qwen3:latest) leads the macro task quality score at 78.7%; its measured median latency is 3.881 seconds. The weighted proposal instead narrowly ranks llama3.2 first (74.7% vs 74.4%); its score rewards speed, but its JSON validity is low, so keep the task and format metrics in view. Task-specific leaders: mistral leads exact intent accuracy (78.0%); mistral leads profile F1 (31.2%). Treat this as a development-pilot choice only: human ratings are still pending, and SA-32 has no Tunisian Arabic prompts in Arabic script.

For structured profile extraction: mistral (ollama) is the current sample leader on profile_f1 (31.2%); treat this as a suggestion, not a final choice.
For grounded answers: qwen3-8b (ollama) is the current sample leader on grounded_fact_match (76.9%); treat this as a suggestion, not a final choice.
For language and multi-turn handling: gemma2-2b (ollama) is the current sample leader on no_reask_heuristic (100.0%); treat this as a suggestion, not a final choice.
The final model choice belongs to the SmartCampus team. No winner should be selected from small samples alone.
