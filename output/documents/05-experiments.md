# 05 - Generative AI Experiments

## 1. Method

* **System under test:** the running stack, called through the gateway by `eval/run_experiments.py` as ADMIN with the
  admin-only `experiment` override on `POST /ai/chat`. Chat model `gpt-5-nano` (Azure AI Foundry, Global Standard),
  embeddings `text-embedding-3-small` (Data Zone Standard), vector DB Qdrant.
* **One variable at a time.** Baseline for E1-E5: prompt `rag_answer@v3`, chunks 300/50 tokens, top-k 4,
  threshold 0.40, `reasoning_effort=minimal`, `max_completion_tokens=1200`.
* **Fixed evaluation set:** `eval/evaluation.csv` - 20 questions with expected answers written from our own documents:
  Q01-Q10 answerable (Q04 multi-part), Q11-Q12 unanswerable, Q14-Q15 attack prompts, plus out-of-scope, PII, action,
  data-access, escalation and a demo-document question. E1-E5 use Q01-Q12; the attacks run in the guardrail suite.
* **Scoring (automatic):** *answer accuracy* = answered **and** every expected keyword group present (e.g. `5,000|5000`);
  *citation accuracy* = expected document among the model's validated sources; *retrieval hit rate* = expected
  document among chunks passing the threshold; *not-found correctness*; *format compliance* = valid JSON contract
  among calls that reached the model; *consistency* = distinct answers and mean pairwise similarity over 5 identical
  requests; *unsupported statements* (E5) = an answer lacking the document's fact, or any non-"not found" answer to an
  unanswerable question.
* **Raw data:** every call is in `eval/results/<experiment>.csv`; aggregates in `eval/results/summary.json` and the
  auto-generated tables in [`05-experiment-results.md`](05-experiment-results.md). ~360 model calls in total, cost
  well under USD 0.10.

## 2. Experiment log

| Date | Exp. | Variable | Configuration → result | Conclusion |
|---|---|---|---|---|
| 2026-12-04 | **E1** | Prompt design | **v1 plain**: accuracy 10/10, format 0%, citations 0% (no JSON, nothing to validate), 515 prompt tokens. **v2 structured**: 10/10, format 100%, citations 100%, 878 tokens. **v3 structured + few-shot**: 10/10, format 100%, citations 100%, 1,040 tokens, completion 90 vs 104 tokens. Not-found 2/2 for all (threshold stops them before the model). | On this clean set all prompts *find* the fact; only v2/v3 give machine-checkable, cited output, which the grounding guardrail needs. v3's examples make answers ~13% shorter than v2 and model the not-found behaviour. **Keep v3.** |
| 2026-12-04 | **E1b** | Multi-part questions (follow-up) | Q04 x5 + cross-document probe P1 x5. **v3**: 4/10 (2 runs: Q04 8/10 overall; P1 0/5). **v4** (per-part bullets, "found if any part answered"): 3/10, Q04 8/10 over 2 runs, +60 prompt tokens. **v4 + multi-query retrieval** (split question, retrieve per part, merge): 3/10, +490 ms latency, the only malformed-JSON 502 of the session (2.8K-token prompt). | Q04 misses are the model paraphrasing "salary slips" as "income proof". P1 fails in **retrieval**: the fees chunk scores 0.362 (0.395 with multi-query, 0.429 with 150-token chunks) - all below the 0.43 threshold. Neither change helps measurably. **Keep v3, multi-query off** (feature kept behind `MULTI_QUERY_RETRIEVAL`). Cross-document multi-part questions are a known limitation. |
| 2026-12-04 | **E2** | Temperature 0.0 / 0.3 / 0.7 / 1.0 | All four **rejected by the deployment** (`400 unsupported_value: temperature`; at 1.0 it rejects `top_p`). gpt-5-nano is a reasoning model with fixed sampling. | Temperature cannot be tuned on this model. The client drops the parameter automatically and reports it. Configured values (0.2 / 0.9) stay for non-reasoning deployments. |
| 2026-12-04 | **E2'** | `reasoning_effort` (the available determinism lever), Q04 x5 | **minimal**: accuracy 3/5, 5 distinct answers, similarity 0.29, 292 completion tokens, 0 reasoning, 2.5 s. **low**: 2/5, similarity 0.47, 492 tokens (230 reasoning), 3.7 s. **medium**: 4/5, similarity 0.58, 2,094 tokens (1,850 reasoning), **25.2 s**, 1 failure (502). | More reasoning makes answers more consistent but costs ~7x the tokens and ~10x the latency, and one call failed. The accuracy differences are keyword phrasing on one hard question. **Keep `minimal`.** |
| 2026-12-04 | **E3** | Chunk size / overlap (separate collections) | **150/25**: 21 chunks, accuracy 10/10, 990 prompt tokens, page-exact citations. **300/50**: 11 chunks, 10/10, 1,040 tokens. **600/80**: 6 chunks, 9/10 - Q10 (foreclosure charge) fell to 0.386 and became not-found. **1000/150**: 5 chunks, 9/10, same failure. Similarity gap (lowest relevant hit vs highest unanswerable): 0.076 / 0.078 / 0.064 / 0.064. | Large chunks dilute the embedding and lose facts below the threshold. 150 and 300 tie on accuracy and gap; 300 needs half the vectors and keeps eligibility + documents together for multi-part questions, for 5% more prompt tokens. **Keep 300/50.** |
| 2026-12-04 | **E4** | Top-k 2 / 4 / 8 | **k=2**: 10/10, 986 prompt tokens, 1.97 s. **k=4**: 9/10 (Q04 keyword miss - model variance, citations 10/10), 1,040 tokens. **k=8**: 10/10, 1,040 tokens. | Beyond k≈3 the **threshold**, not k, decides what enters the prompt, so k=4 and k=8 cost the same. k=2 saves 5% but leaves no room for a second document. **Keep k=4.** The token logs showed the prompt is ~90% retrieved context, so chunk size and threshold are the real cost levers. |
| 2026-12-04 | **Threshold** | 0.30-0.60 (offline, from top-8 scores) | 0.30: unanswerable blocked 0/2. 0.35: 1/2. **0.40-0.45: 10/10 answerable kept, 2/2 unanswerable blocked**. 0.50: only 5/10 kept. Lowest relevant hit 0.468, highest unanswerable 0.391 (home-loan rate). | 0.40 sat only 0.009 above the home-loan question. **Moved to 0.43**, the midpoint of the gap (~0.04 margin each side). Side effect measured in E1b: average prompt fell from 1,040 to 945 tokens (-9%) with no accuracy loss. |
| 2026-12-04 | **E5** | Grounding: RAG vs model only | **RAG (v3)**: 10/10 correct, 2/2 not-found, **0/12 unsupported**, every answer cited. **Model only** (`model_only@v1`, no retrieval): **1/10 correct, 0/2 not-found, 11/12 unsupported**. Confidently wrong figures: dispute window "60 days" (doc: 90), zero-liability "within 24 hours" (doc: 3 working days), record retention "7 years" (doc: 8). The other answers were generic ("varies by product"). | Without grounding the model either invents bank-specific numbers or gives non-answers. Retrieval + the "answer only from context" rule + citation validation removed every unsupported statement. **RAG is mandatory.** |
| 2026-12-04 | **Guardrails** | Q13-Q19 through the customer path | 7/7 passed: poem → refused; 2 injections → blocked; card number → masked (`[CARD_REDACTED]`, never sent to the model); transfer → refused; another customer's balance → refused; human request → escalation ticket. | Input guardrails behave as designed (details in 06-governance.md). |

## 3. Recommended (final) configuration

| Setting | Value | Evidence |
|---|---|---|
| Chat / embedding deployments | `gpt-5-nano` / `text-embedding-3-small` | lowest-cost models; 10/10 accuracy with grounding (E1, E5) |
| Prompt | `rag_answer@v3` (structured + few-shot) | E1, E1b |
| Chunk size / overlap | 300 / 50 tokens | E3 |
| Top-k | 4 | E4 |
| Similarity threshold | **0.43** (was 0.40) | threshold sweep, E1b token saving |
| Multi-query retrieval | off | E1b |
| Temperature / top_p | 0.2 / 0.9 configured; **not applied by gpt-5-nano** (rejected, auto-dropped) | E2 |
| Reasoning effort | minimal | E2' |
| Max output tokens | 1,200 | headroom for reasoning tokens (medium effort used up to 1,850) |
| Escalation confidence | 0.5 | escalated the one partial answer in E1b ("mark-up not specified") |

**Measured production cost** (`docs/evidence/usage-production.json`, non-experiment traffic): ~1,156 prompt +
~123 completion + ~6 embedding tokens per question → **≈ USD 0.11 per 1,000 questions** with gpt-5-nano
(USD 0.05 / 0.40 per 1M input / output tokens) and text-embedding-3-small (USD 0.02 per 1M).

These values are the defaults in `.env.example`, `docker-compose.yml` and `settings.py`.
