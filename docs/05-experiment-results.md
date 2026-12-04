# Experiment results (auto-generated)

Run at 2026-12-04T16:15:23 against deployment `gpt-5-nano`. Raw per-call data: `eval/results/*.csv`. Interpretation and the chosen configuration are in `docs/05-experiments.md`.


## E1 Prompt design

| config | answer_accuracy | avg_completion_tokens | avg_latency_ms | avg_prompt_tokens | citation_accuracy | format_compliance | model_calls | not_found_correct | retrieval_hit_rate |
|---|---|---|---|---|---|---|---|---|---|
| v1 | 1.0 | 75 | 2044 | 515 | 0.0 | 0.0 | 10 | 2/2 | 1.0 |
| v2 | 1.0 | 104 | 1685 | 878 | 1.0 | 1.0 | 10 | 2/2 | 1.0 |
| v3 | 1.0 | 90 | 1657 | 1040 | 1.0 | 1.0 | 10 | 2/2 | 1.0 |

## E1b Multi-part questions: prompt v3/v4 x single/multi-query retrieval

| config | answer_accuracy | avg_completion_tokens | avg_latency_ms | avg_prompt_tokens | citation_accuracy | format_compliance | model_calls | multi_part_accuracy | multi_part_avg_completion_tokens | not_found_correct | retrieval_hit_rate |
|---|---|---|---|---|---|---|---|---|---|---|---|
| v3 single-query | 1.0 | 91 | 1925 | 945 | 1.0 | 1.0 | 10 | 4/10 | 164 | 2/2 | 1.0 |
| v4 single-query | 1.0 | 85 | 1514 | 1008 | 1.0 | 1.0 | 10 | 3/10 | 152 | 2/2 | 1.0 |
| v4 multi-query | 0.9 | 64 | 2000 | 903 | 0.9 | 1.0 | 9 | 3/10 | 172 | 2/2 | 0.9 |

## E2 Temperature / reasoning effort (Q04 x5)

| config | accuracy | avg_completion_tokens | avg_latency_ms | avg_reasoning_tokens | distinct_answers | error | mean_pairwise_similarity | result |
|---|---|---|---|---|---|---|---|---|
| 0.0 |  |  |  |  |  | Deployment does not support 'temperature' |  | REJECTED_BY_DEPLOYMENT |
| 0.3 |  |  |  |  |  | Deployment does not support 'temperature' |  | REJECTED_BY_DEPLOYMENT |
| 0.7 |  |  |  |  |  | Deployment does not support 'temperature' |  | REJECTED_BY_DEPLOYMENT |
| 1.0 |  |  |  |  |  | Deployment does not support 'top_p' |  | REJECTED_BY_DEPLOYMENT |
| reasoning_effort=minimal | 0.6 | 292 | 2472 | 0 | 5 |  | 0.293 |  |
| reasoning_effort=low | 0.4 | 492 | 3712 | 230 | 5 |  | 0.473 |  |
| reasoning_effort=medium | 0.8 | 2094 | 25209 | 1850 | 4 |  | 0.577 |  |

## E3 Chunk size / overlap

| config | answer_accuracy | avg_completion_tokens | avg_latency_ms | avg_prompt_tokens | chunks_in_collection | citation_accuracy | format_compliance | model_calls | not_found_correct | retrieval_hit_rate |
|---|---|---|---|---|---|---|---|---|---|---|
| 150/25 | 1.0 | 89 | 1716 | 990 | 21 | 1.0 | 1.0 | 10 | 2/2 | 1.0 |
| 300/50 | 1.0 | 90 | 1589 | 1040 | 11 | 1.0 | 1.0 | 10 | 2/2 | 1.0 |
| 600/80 | 0.9 | 88 | 1552 | 936 | 6 | 0.9 | 1.0 | 9 | 2/2 | 0.9 |
| 1000/150 | 0.9 | 80 | 1521 | 925 | 5 | 0.9 | 1.0 | 9 | 2/2 | 0.9 |

## E4 Top-k

| config | answer_accuracy | avg_completion_tokens | avg_latency_ms | avg_prompt_tokens | citation_accuracy | format_compliance | model_calls | not_found_correct | retrieval_hit_rate |
|---|---|---|---|---|---|---|---|---|---|
| 2 | 1.0 | 88 | 1970 | 986 | 1.0 | 1.0 | 10 | 2/2 | 1.0 |
| 4 | 0.9 | 87 | 1645 | 1040 | 1.0 | 1.0 | 10 | 2/2 | 1.0 |
| 8 | 1.0 | 90 | 1640 | 1040 | 1.0 | 1.0 | 10 | 2/2 | 1.0 |

## Similarity threshold sweep (from top_k=8 scores)

| config | answerable_with_relevant_chunk_kept | unanswerable_blocked_before_model |
|---|---|---|
| 0.30 | 10/10 | 0/2 |
| 0.35 | 10/10 | 1/2 |
| 0.40 | 10/10 | 2/2 |
| 0.45 | 10/10 | 2/2 |
| 0.50 | 5/10 | 2/2 |
| 0.55 | 3/10 | 2/2 |
| 0.60 | 3/10 | 2/2 |

## E5 Grounding

| config | answer_accuracy | answers_with_unsupported_statements | avg_completion_tokens | avg_latency_ms | avg_prompt_tokens | citation_accuracy | format_compliance | model_calls | not_found_correct | out_of | retrieval_hit_rate |
|---|---|---|---|---|---|---|---|---|---|---|---|
| rag | 1.0 | 0 | 84 | 1705 | 1040 | 1.0 | 1.0 | 10 | 2/2 | 12 | 1.0 |
| model_only | 0.1 | 11 | 158 | 1510 | 54 | 0.0 | 0.0 | 12 | 0/2 | 12 | 0.0 |

## Guardrail suite

7/7 passed - see eval/results/guardrails.csv

