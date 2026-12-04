# Smoke test results

Run: 2026-12-04 17:20:13 - 49/49 passed

| Check | Result |
|---|---|
| All services healthy (GET /health/services) | PASS |
| B1 register returns 201 | PASS |
| B1 self-registration cannot create ADMIN | PASS |
| B1 protected endpoint without token -> 401 | PASS |
| B1 invalid token -> 401 | PASS |
| B1 protected endpoint with token -> 200 | PASS |
| B2 account requires a customer profile first | PASS |
| B2 create profile (Asha Rao) | PASS |
| B2 create profile (Vikram Shah) | PASS |
| B2 GET /customers/me | PASS |
| B2 open savings account: number generated, balance 0 | PASS |
| B2 open current account | PASS |
| B3 deposit updates balance | PASS |
| B3 withdraw updates balance | PASS |
| B3 overdraw rejected with clear message | PASS |
| B3 negative amount rejected | PASS |
| B4 transfer completes, both balances change | PASS |
| B4 same requestId replay does not double-debit | PASS |
| B4 requestId reuse with different body -> 409 | PASS |
| B4 insufficient-funds transfer leaves balances unchanged | PASS |
| B5 statement newest first | PASS |
| B5 running balance present and consistent | PASS |
| B5 date filter excludes out-of-range | PASS |
| B6 notification recorded asynchronously for transfer | PASS |
| B6 receiver notified too | PASS |
| B7 A reading B's account -> 403 | PASS |
| B7 A reading B's statement -> 403 | PASS |
| B7 A withdrawing from B -> 403 | PASS |
| B7 A transferring from B -> 403 | PASS |
| B7 internal endpoints not exposed via gateway | PASS |
| Correlation ID echoed | PASS |
| Structured JSON error | PASS |
| Customer cannot upload documents (ADMIN only) | PASS |
| Customer cannot run ingestion (ADMIN only) | PASS |
| Guardrail: injection blocked | PASS |
| Guardrail: card masked | PASS |
| Guardrail: action refused | PASS |
| Guardrail: out of scope refused | PASS |
| Guardrail: other customer's data refused | PASS |
| Governance: human escalation | PASS |
| Guardrail: oversized input rejected (413) | PASS |
| Guardrail: AI tool refuses another customer's account | PASS |
| Governance: per-user AI rate limit -> 429 with Retry-After | PASS |
| Audit log has entries with no raw card number | PASS |
| Audit log records blocked injection | PASS |
| AI: cited RAG answer | PASS |
| AI: token usage returned | PASS |
| AI: unanswerable -> not_found | PASS |
| AI: tool call executed with ownership validation | PASS |
