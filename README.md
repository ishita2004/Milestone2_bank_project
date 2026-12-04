# Nimbus Retail Bank - Microservices + Generative AI Capstone

A retail-bank prototype built as 8 microservices (FastAPI) with a customer-facing AI Assistant that answers policy
questions from approved documents in **Azure Blob Storage** (RAG over **Qdrant**) and explains a customer's own
transactions through **Azure OpenAI function calling** - with PII masking, injection blocking, grounding checks,
audit logging, rate limiting and human escalation. Everything runs locally with one `docker compose` command.

*Nimbus Retail Bank is fictional; the documents in `sample-docs/` are original training material.*

```
client ──► api-gateway :8080 ──► auth · customer · account · transaction · notification · document · ai-assistant
                                     │            │          │   └─outbox─► RabbitMQ ─► notification
                                     │            └──────────┘ (atomic, idempotent balance ops)
                                document ─► Azure Blob (bank-policies) ◄─ ai-assistant ─► Azure OpenAI
                                                                              └─► Qdrant
```

| Doc | Content |
|---|---|
| [docs/01-use-cases.md](docs/01-use-cases.md) | AI use cases, value / data / risk, what AI must not do |
| [docs/02-llm-fundamentals.md](docs/02-llm-fundamentals.md) | tokens, context window, hallucination, grounding, parameters, cost per 1,000 questions |
| [docs/03-architecture.md](docs/03-architecture.md) | service diagram, data ownership, event flow, AI flow, deployment |
| [docs/04-rag-evidence.md](docs/04-rag-evidence.md) | RAG pipeline and evidence index |
| [docs/05-experiments.md](docs/05-experiments.md) | experiment method, log, final configuration (+ `05-experiment-results.md`) |
| [docs/06-governance.md](docs/06-governance.md) | Responsible-AI note, guardrails, test results |
| [postman/](postman/bank-genai.postman_collection.json) | 55-request API collection (core + AI + guardrails + governance) |
| [prompts/](prompts/) | versioned prompt templates (v3 in production; v4 tested and not adopted) |
| [eval/](eval/) | evaluation set and experiment runner |
| [output/](output/SUBMISSION-CHECKLIST.md) | submission bundle: Appendix E checklist with evidence for every item, presentation PDF, screenshots, documents, Postman collection, test results |

## Status (2026-12-04)

| Check | Result |
|---|---|
| Unit tests | 61/61 pass |
| End-to-end smoke test (B1-B7, guardrails, AI with gpt-5-nano) | 49/49 pass |
| RAG test set | 10/10 answered with the correct citation, 2/2 "not found" |
| Guardrail suite | 7/7 |
| Live demo script (steps 9-18) | runs end to end - `docs/evidence/demo-run.txt` |
| Cost | about USD 0.11 per 1,000 questions (gpt-5-nano + text-embedding-3-small) |

## 1. Prerequisites

* Docker Desktop (or Docker Engine) with Compose v2 - about 3 GB free disk
* Python 3.10+ on the host (standard library only) to run the smoke test, demo and experiment scripts
* An Azure subscription with
  * an **Azure OpenAI / Azure AI Foundry** resource with a **chat** deployment (tested with `gpt-5-nano`) and an
    **embedding** deployment (`text-embedding-3-small`)
  * an **Azure Storage account** (Blob)

## 2. Azure setup

### 2.1 Azure OpenAI deployments (Azure AI Foundry portal)
1. Open https://ai.azure.com → your project/resource → **Models + endpoints** → **Deploy model**.
2. Deploy **gpt-5-nano** (Global Standard). Note the deployment name.
3. Deploy **text-embedding-3-small** (Standard or Global Standard). Note the deployment name.
4. From the resource's **Keys and Endpoint** page copy the endpoint
   (`https://<resource>.cognitiveservices.azure.com/` or `https://<resource>.openai.azure.com/`) and **Key 1**.

CLI alternative:
```bash
az cognitiveservices account deployment create -g <rg> -n <resource> --deployment-name text-embedding-3-small \
  --model-name text-embedding-3-small --model-version 1 --model-format OpenAI --sku-name Standard --sku-capacity 50
```
If the embedding model lives in a different resource, also set `AZURE_OPENAI_EMBEDDING_ENDPOINT` /
`AZURE_OPENAI_EMBEDDING_API_KEY`.

### 2.2 Blob Storage container
```bash
az storage account create -n <storageaccount> -g <rg> -l eastus --sku Standard_LRS --kind StorageV2 \
  --min-tls-version TLS1_2 --allow-blob-public-access false
az storage container create -n bank-policies --account-name <storageaccount> --auth-mode login
az storage account show-connection-string -n <storageaccount> -g <rg> --query connectionString -o tsv
```
(document-service also creates the container on first upload if it is missing.)

## 3. Configure

```powershell
copy .env.example .env        # macOS/Linux: cp .env.example .env
```
Fill in `AZURE_OPENAI_*`, `AZURE_STORAGE_CONNECTION_STRING`, and long random values for `JWT_SECRET`,
`INTERNAL_SERVICE_KEY`, `ADMIN_PASSWORD`, `RABBITMQ_PASSWORD`. **`.env` is git-ignored - never commit it.**
The ADMIN user (`ADMIN_EMAIL` / `ADMIN_PASSWORD`) is created on first start; self-registration only creates customers.

## 4. Start (one command)

```powershell
docker compose up --build -d --wait
```
`--wait` returns when all 10 containers are healthy (about 1-2 minutes on first build). Check:

```powershell
docker compose ps
curl http://localhost:8080/health/services
```

| URL | What |
|---|---|
| http://localhost:8080 | **Web UI** (log in, accounts, transfers, AI assistant, admin: documents/ingestion/audit) and API gateway |
| http://localhost:15672 | RabbitMQ console (`RABBITMQ_USER` / `RABBITMQ_PASSWORD`) |
| http://localhost:6333/dashboard | Qdrant dashboard (collections, points) |

## 5. Load the documents (Blob → vector DB)

```powershell
python scripts/seed_documents.py
```
Uploads the five core documents in `sample-docs/` through document-service into the `bank-policies` container, then
calls `POST /ai/ingest` (read → extract → chunk → embed → upsert). Running it again re-uploads the same bytes and
the ingestion reports every document `unchanged` - no duplicate chunks.

## 6. Tests

```powershell
python scripts/smoke_test.py                                            # end-to-end B1-B7, guardrails, AI (49 checks)
docker compose run --rm --no-deps ai-assistant-service python -m pytest -q   # 61 unit tests: guardrails, LLM errors, chunking, tools
python eval/run_experiments.py                                          # experiments E1-E5 + guardrail suite
python scripts/collect_evidence.py                                      # evidence files into docs/evidence/
```
Smoke-test results are written to `docs/evidence/smoke-test-results.md`.

## 7. Live demo (assessment section 8)

```powershell
docker compose down -v ; docker compose up --build -d --wait ; python scripts/seed_documents.py
python scripts/demo.py
```
`demo.py` walks through steps 9-18 with pauses: health → two customers + accounts → deposit/transfer/notification →
403 → ADMIN uploads `sample-docs/demo/fixed-deposit-rates.txt` and ingests → question answered only by the new
document (with citation) → not-found → "explain my last three transactions" with the tool call → card number +
injection (masked, blocked, audit entry) → token usage, cost and final configuration.

## 8. API summary

| Service | Endpoints |
|---|---|
| auth | `POST /auth/register`, `POST /auth/login`, `GET /auth/validate`, `GET /auth/me` |
| customer | `POST /customers`, `GET /customers/me`, `PUT /customers/me`, `PATCH /customers/{user_id}/kyc` (ADMIN) |
| account | `POST /accounts`, `GET /accounts`, `GET /accounts/{id}` |
| transaction | `POST /transactions/deposit`, `/withdraw`, `/transfer` (`requestId`), `GET /accounts/{id}/statement?from=&to=`, `GET /transactions/recent` |
| notification | `GET /notifications` |
| document (ADMIN) | `POST /documents`, `GET /documents`, `GET /documents/{name}`, `DELETE /documents/{name}` |
| ai-assistant | `POST /ai/chat`, `POST /ai/explain-transactions`, `POST /ai/ingest` (ADMIN), `GET /ai/vector-stats`, `/ai/audit`, `/ai/usage`, `/ai/escalations`, `/ai/config` (ADMIN) |
| all | `GET /health`; gateway also `GET /health/services` |

Every service also serves OpenAPI docs internally at `/docs`.

## 9. Repository layout

```
docker-compose.yml   .env.example   README.md
services/<8 services>/   app.py, common.py, Dockerfile, requirements.txt   (+ ai: llm, rag, guardrails, prompts, tools, store, tests/)
services/_shared/common.py   source of the per-service common.py (python scripts/sync_common.py)
prompts/             rag_answer v1-v3, transaction_explainer v1, model_only v1 (YAML, versioned)
sample-docs/         5 core documents (PDF, DOCX, TXT) + demo/ (uploaded live)
eval/                evaluation.csv, run_experiments.py, results/
docs/                01-06 + evidence/ + presentation/ (slide source)
output/              SUBMISSION-CHECKLIST.md, presentation.pdf, documents/, postman/, screenshots/, evidence/
postman/             API collection
scripts/             smoke_test, demo, seed_documents, collect_evidence, build_* generators
```

## 10. Stop / reset

```powershell
docker compose down        # keep data
docker compose down -v     # wipe all volumes (clean-state demo)
```

## Security notes
* No secrets in code or Git: configuration comes only from environment variables / `.env`.
* Compose refuses to start without `JWT_SECRET`, `INTERNAL_SERVICE_KEY` and `ADMIN_PASSWORD`.
* Only Azure OpenAI is used for chat and embeddings; all RAG documents are read from Azure Blob Storage.
