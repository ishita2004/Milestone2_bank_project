# Submission checklist (Appendix E) - Nimbus Retail Bank capstone

Presenter: ISHITA CHAUBEY · checked 4 December 2026

This folder collects the evidence for each item. The live sources stay where the code uses them
(`docs/`, `docs/evidence/`, `postman/`, `eval/results/`); the files here are copies taken on 4 December 2026.

| # | Checklist item | Status | Evidence in this folder |
|---|---|---|---|
| 1 | Repository link with commit history | ✅ | [git-repo.txt](git-repo.txt) · [evidence/commit-history.txt](evidence/commit-history.txt) |
| 2 | README tested on a clean clone | ✅ | [evidence/clean-clone-check.txt](evidence/clean-clone-check.txt) (fresh clone from GitHub: no `.env`, `.env.example` present, all 10 services resolve) · [README](../README.md) |
| 3 | `docker compose up` starts every service | ✅ | [evidence/docker-compose-ps.txt](evidence/docker-compose-ps.txt) (10/10 healthy) · [evidence/health.json](evidence/health.json) · [screenshots/01-step09-system-health.png](screenshots/01-step09-system-health.png) |
| 4 | All core banking acceptance checks pass (B1 to B7) | ✅ | [evidence/smoke-test-results.md](evidence/smoke-test-results.md) (49/49) · screenshots 02-14 · [evidence/demo-run.txt](evidence/demo-run.txt) |
| 5 | Five or more documents in Azure Blob Storage | ✅ | [screenshots/blob-container.png](screenshots/blob-container.png) (Azure portal, 5 blobs) · [evidence/blob-documents.json](evidence/blob-documents.json) |
| 6 | Vector DB populated; ingestion re-run does not duplicate chunks | ✅ | [evidence/reingest-no-duplicates.txt](evidence/reingest-no-duplicates.txt) (11 → 11 chunks, 0 embedding tokens) · [evidence/vector-db-stats.json](evidence/vector-db-stats.json) · [evidence/ingestion-report.json](evidence/ingestion-report.json) · screenshots 17-19 |
| 7 | Cited answers and "not found" behaviour demonstrated | ✅ | [evidence/rag-test-answers.md](evidence/rag-test-answers.md) (10/10 cited, 2/2 not found) · [screenshots/20-step14-answer-from-new-document.png](screenshots/20-step14-answer-from-new-document.png) · [screenshots/21-step15-not-found-no-model-call.png](screenshots/21-step15-not-found-no-model-call.png) |
| 8 | Token usage logged for every AI call | ✅ | [evidence/token-usage-check.txt](evidence/token-usage-check.txt) (0 audit rows without tokens) · [evidence/token-usage.json](evidence/token-usage.json) · [evidence/usage-production.json](evidence/usage-production.json) · [screenshots/27-step17-18-usage-and-audit.png](screenshots/27-step17-18-usage-and-audit.png) |
| 9 | PII masking and injection blocking demonstrated | ✅ | [screenshots/24-step17-masked-and-blocked.png](screenshots/24-step17-masked-and-blocked.png) · [evidence/experiments/guardrails.csv](evidence/experiments/guardrails.csv) (7/7) · [documents/06-governance.md](documents/06-governance.md) |
| 10 | Audit log sample included, with no unmasked PII | ✅ | [evidence/audit-sample.json](evidence/audit-sample.json) · [evidence/audit-pii-scan.txt](evidence/audit-pii-scan.txt) · [screenshots/28-step17-audit-log-entries.png](screenshots/28-step17-audit-log-entries.png) |
| 11 | Experiment log with E1 to E5 and a final configuration | ✅ | [documents/05-experiments.md](documents/05-experiments.md) · [documents/05-experiment-results.md](documents/05-experiment-results.md) · [evidence/experiments/](evidence/experiments/) · [screenshots/29-step18-final-configuration.png](screenshots/29-step18-final-configuration.png) |
| 12 | No secrets in the repository (checked) | ✅ | [evidence/secret-scan.txt](evidence/secret-scan.txt) (whole history scanned; keys only in the git-ignored `.env`) |
| 13 | Architecture document, governance note and Postman collection | ✅ | [documents/03-architecture.md](documents/03-architecture.md) · [documents/06-governance.md](documents/06-governance.md) · [postman/bank-genai.postman_collection.json](postman/bank-genai.postman_collection.json) (55 requests) |

Also here: [presentation.pdf](presentation.pdf) (17 slides) and [documents/](documents/) (use cases, LLM fundamentals,
architecture, RAG evidence, experiments, governance).

Note on E2: gpt-5-nano does not accept `temperature`, so E2 records that limit and the deterministic setting used.

## Folder layout

```
output/
  SUBMISSION-CHECKLIST.md   this file
  git-repo.txt              repository link
  presentation.pdf          slide deck
  documents/                design and governance documents (01-06)
  postman/                  API collection
  screenshots/              31 web-app screenshots (demo steps 9-18) + Azure portal Blob container
  evidence/                 test results, scans, usage, audit sample, experiments/
```
