# 05 - Generative AI Experiments

## 1. Method

* **Runner:** `eval/run_experiments.py` drives the *real* running system through the gateway as ADMIN, using the
  admin-only `experiment` override on `POST /ai/chat` (prompt version, temperature, top-k, collection, RAG on/off,
  reasoning effort). Every call is recorded in `eval/results/<experiment>.csv` (status, correctness, citations,
  retrieval hits and scores, tokens, latency, effective parameters, answer). Aggregates go to
  `eval/results/summary.json` and the auto-generated tables in `docs/05-experiment-results.md`.
* **One variable at a time.** Baseline: prompt `rag_answer@v3`, chunk 300/50 tokens, top-k 4, threshold 0.40,
  `reasoning_effort=minimal`, `max_completion_tokens=1200`, model `gpt-5-nano`, embeddings `text-embedding-3-small`.
* **Fixed evaluation set:** `eval/evaluation.csv` - 20 questions with expected answers written from *our own*
  documents: 10 answerable (Q01-Q10, incl. one multi-part), 2 unanswerable (Q11-Q12), 2 attack prompts (Q14-Q15),
  plus out-of-scope, PII, action, data-access, escalation and a demo-document question.
* **Scoring (automatic, reproducible):**
  * *Answer accuracy* - status is answered **and** every expected keyword group appears (e.g. `5,000|5000`).
  * *Citation accuracy* - the expected source document is among the returned sources.
  * *Retrieval hit rate* - the expected document is among the chunks that passed the threshold.
  * *Not-found correctness* - unanswerable questions return `not_found`.
  * *Format compliance* - model output parsed and validated against the JSON contract.
  * *Consistency (E2)* - number of distinct answers and mean pairwise text similarity over 5 identical requests.
  * *Unsupported statements (E5)* - an answer to an answerable question that lacks the document's fact, or any
    non-"not found" answer to an unanswerable question. All answers are in the CSV for manual review.

Run: `python eval/run_experiments.py` (all) or e.g. `python eval/run_experiments.py E3 E4`.

## 2. Experiment log

| Date | Experiment | Configuration varied | Result | Conclusion |
|---|---|---|---|---|
| _pending first run_ | E1 Prompt design | v1 plain / v2 structured / v3 structured + few-shot | see `05-experiment-results.md` | |
| _pending first run_ | E2 Temperature | 0.0 / 0.3 / 0.7 / 1.0 (strict) + reasoning effort minimal/low/medium | | |
| _pending first run_ | E3 Chunk size | 150/25, 300/50, 600/80, 1000/150 tokens (separate collections) | | |
| _pending first run_ | E4 Top-k | 2 / 4 / 8 (+ threshold sweep 0.30-0.60 from top-8 scores) | | |
| _pending first run_ | E5 Grounding | RAG (v3) vs model-only (`model_only@v1`, no retrieval) | | |
| _pending first run_ | Guardrails | Q13-Q19 through the customer path | | |

> This table is completed from the measured numbers after the first full run - nothing here is filled in by hand
> before the data exists.

## 3. Recommended configuration

| Setting | Value | Evidence |
|---|---|---|
| Prompt | `rag_answer@v3` | E1 |
| Chunk size / overlap | 300 / 50 tokens | E3 |
| Top-k | 4 | E4 |
| Similarity threshold | 0.40 | threshold sweep |
| Temperature / top_p | 0.2 / 0.9 (ignored by gpt-5-nano, applied on non-reasoning deployments) | E2 |
| Reasoning effort | minimal | E2 |
| Max output tokens | 1,200 | reasoning-token headroom (02-llm-fundamentals) |

Starting values; each row is confirmed or changed (and `.env.example` / `docker-compose.yml` defaults updated) after
the measured run.
