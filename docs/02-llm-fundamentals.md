# 02 - LLM Fundamentals in the AI Assistant

## 1. Concepts (and why they matter in a bank)

**Tokens.** A model reads and writes *tokens*, sub-word pieces (roughly ¾ of an English word). Billing, latency and
limits are all counted in tokens, not characters. GPT-4o/GPT-5 models use the `o200k_base` tokenizer, which the
service uses (via `tiktoken`) to size chunks and to measure input questions.

**Context window.** The maximum number of tokens (system prompt + few-shot examples + retrieved passages + question
+ answer) the model can attend to in one call. Anything outside the window does not exist for the model. RAG works by
choosing *which* few hundred tokens of the bank's documents enter the window; top-k and chunk size control that budget.

**Reasoning tokens.** `gpt-5-nano` is a reasoning model: before writing visible output it spends hidden "reasoning
tokens", which are billed as completion tokens and count against `max_completion_tokens`. The service logs them
separately (`reasoning_tokens`) and sets `reasoning_effort=minimal` for these short, extractive tasks. If the budget is
exhausted with no visible answer (`finish_reason=length`, empty content) it retries once with double the budget.

**Hallucination.** A fluent, confident statement that is not supported by evidence. LLMs predict plausible text;
asked "what is the cheque bounce fee?", a model with no documents will produce a typical-sounding figure that may be
wrong for *this* bank (experiment E5 measures exactly this).

**Grounding.** Constraining the answer to retrieved, approved text and making it cite that text. In a bank, an
ungrounded answer about a fee, eligibility rule or dispute deadline is a conduct and regulatory risk, so the service
(1) refuses to call the model when nothing relevant is retrieved, (2) instructs it to answer only from context, and
(3) rejects any answer whose citations do not match retrieved passages ("no source → no answer").

## 2. Token accounting (implemented)

Every Azure OpenAI call - chat, tool round, JSON repair, query embedding, ingestion embedding - reads the `usage`
field of the API response and logs one structured line, e.g.:

```json
{"service":"ai-assistant-service","correlation_id":"...","msg":"llm usage","operation":"chat:rag_answer@v3",
 "deployment":"gpt-5-nano","prompt_tokens":1043,"completion_tokens":96,"reasoning_tokens":0,"total_tokens":1139,
 "finish_reason":"stop","latency_ms":1840,"attempts":1,"params":{"reasoning_effort":"minimal","max_completion_tokens":1200}}
```

The totals are also returned to the client in `usage` and stored in the audit table. `GET /ai/usage` (ADMIN)
aggregates them.

## 3. Input limits

| Limit | Value | Behaviour |
|---|---|---|
| `MAX_INPUT_CHARS` | 2,000 characters | HTTP 413 `INPUT_TOO_LONG`, audited as `REJECTED_INPUT_TOO_LONG` |
| `MAX_INPUT_TOKENS` | 500 tokens | same |

Questions are **rejected, not truncated**: truncating a banking question can silently change its meaning (e.g.
dropping "...for a current account"). 500 tokens is ~10x a typical customer question, bounds prompt-injection payload
size and keeps worst-case prompt cost predictable.

## 4. Generation parameters

| Parameter | Policy Q&A | Transaction explanation | Why |
|---|---|---|---|
| `temperature` | 0.2 | 0.3 | Low randomness for factual, repeatable answers; slightly higher for natural phrasing of explanations |
| `top_p` | 0.9 | 0.9 | Trims the long tail of unlikely tokens |
| `max_completion_tokens` | 1,200 | 1,200 | Answers are ≤120 words (~200 tokens); headroom covers reasoning tokens |
| `reasoning_effort` | minimal | minimal | Short extractive tasks need little reasoning; higher effort adds hidden (billed) tokens and latency - compared in E2 |
| `response_format` | `json_object` | `json_object` (final round) | Enables validation of the `{found, answer, sources, confidence}` contract |

All are environment variables (`TEMPERATURE`, `TOP_P`, `TX_TEMPERATURE`, `MAX_OUTPUT_TOKENS`, `REASONING_EFFORT`).

**Important model behaviour (found during testing).** Reasoning models such as `gpt-5-nano` only accept the default
`temperature`=1 and reject `top_p`. The client detects the `unsupported_value / unsupported_parameter` error, drops
the parameter, remembers it for the deployment, retries, and reports it in every response
(`model.dropped_unsupported_params`) and in `GET /ai/config`. So the configured values take effect on deployments
that support them (e.g. gpt-4o-mini) and are visibly ignored on reasoning models, where determinism is instead
achieved with grounding, JSON output and low `reasoning_effort`. Experiment E2 documents this.

## 5. Cost per 1,000 questions

Formula (implemented in `GET /ai/usage`, prices configurable in `.env`):

```
cost / 1,000 questions = 1000 × (avg_prompt_tokens × input_price + avg_completion_tokens × output_price
                                 + avg_embedding_tokens × embedding_price) / 1,000,000
```

Prices used (USD per 1M tokens, Azure OpenAI Global Standard list prices at the time of writing - verify on the
Azure pricing page for your region): gpt-5-nano input **0.05**, output **0.40**; text-embedding-3-small **0.02**.

| Measured average per question (policy Q&A, from token logs) | Tokens |
|---|---|
| Prompt | see `docs/evidence/usage.json` |
| Completion (incl. reasoning) | see `docs/evidence/usage.json` |
| Query embedding | see `docs/evidence/usage.json` |
| **Estimated cost per 1,000 questions** | see `docs/evidence/usage.json` → `estimated_cost_usd.per_1000_questions` |

Worked example with an illustrative profile of 1,100 prompt + 120 completion + 12 embedding tokens:
1000 × (1100×0.05 + 120×0.40 + 12×0.02) / 1e6 = **USD 0.10 per 1,000 questions**. The prompt side (retrieved context)
dominates the token count, so top-k and chunk size are the main cost levers - see E3/E4 in `docs/05-experiments.md`
for the measured numbers behind the final configuration.
