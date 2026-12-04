# 03 - Architecture: Nimbus Retail Bank on Microservices with a Generative AI Assistant

## 1. Overview

The prototype replaces a banking monolith with eight independently built and deployed FastAPI services, plus three
infrastructure containers (RabbitMQ, Qdrant) and two Azure managed services (Azure OpenAI, Azure Blob Storage). The
whole system starts with one command (`docker compose up --build -d`) and exposes a single entry point, the API
gateway on `http://localhost:8080`.

```mermaid
flowchart TB
    client["Client<br/>(Postman / scripts)"] -->|HTTPS + JWT<br/>X-Correlation-ID| gw[api-gateway<br/>routing · JWT check · rate limit]
    gw -->|validate token| auth[auth-service]
    gw --> cust[customer-service]
    gw --> acct[account-service]
    gw --> txn[transaction-service]
    gw --> notif[notification-service]
    gw --> doc[document-service]
    gw --> ai[ai-assistant-service]

    auth --- authdb[(users<br/>SQLite)]
    cust --- custdb[(customers<br/>SQLite)]
    acct --- acctdb[(accounts + operations<br/>SQLite)]
    txn --- txndb[(transfers · ledger · outbox<br/>SQLite)]
    notif --- notifdb[(notifications<br/>SQLite)]
    ai --- aidb[(audit · escalations<br/>ingestion state<br/>SQLite)]

    acct -->|REST: profile exists?| cust
    txn -->|REST: ownership + atomic op| acct
    txn -->|outbox relay<br/>transfer.completed| mq{{RabbitMQ<br/>bank.events}}
    auth -->|user.login| mq
    mq -->|durable queue| notif

    doc -->|upload/list/fetch/delete| blob[(Azure Blob Storage<br/>container bank-policies)]
    ai -->|read blobs| blob
    ai -->|embeddings + chat| aoai[Azure OpenAI<br/>gpt-5-nano · text-embedding-3-small]
    ai --- qd[(Qdrant<br/>vector DB)]
    ai -->|tool: get_recent_transactions<br/>with caller's JWT| txn
    ai -->|own accounts| acct
```

## 2. Services and data ownership

| Service | Responsibility | Own data store | Talks to |
|---|---|---|---|
| **api-gateway** | Single entry point; path routing; validates every non-public request by calling `auth-service /auth/validate`; per-user/IP rate limit (`GATEWAY_RATE_LIMIT_PER_MINUTE`); generates/propagates `X-Correlation-ID`; hides `/internal/*` routes; aggregated `/health/services` | none (in-memory counters) | all services |
| **auth-service** | Registration (always `CUSTOMER`), login, JWT (HS256, 2 h) issue and validation, PBKDF2-SHA256 password hashing; ADMIN seeded from env - cannot be self-registered | `auth_data` volume - `users` | RabbitMQ (`user.login`) |
| **customer-service** | Customer profile and KYC status; ADMIN can change KYC | `customer_data` - `customers` | - |
| **account-service** | Open savings/current account (11-digit number, balance 0), list, view; the **only** service that changes balances (`/internal/operations`, atomic + idempotent) | `account_data` - `accounts`, `operations` | customer-service |
| **transaction-service** | Deposit, withdraw, transfer (idempotent by `requestId`), statement with date filter and running balance; transactional outbox | `transaction_data` - `transfers`, `ledger`, `outbox` | account-service, RabbitMQ |
| **notification-service** | Consumes `transfer.completed` and `user.login`; records notifications for sender and receiver; `GET /notifications` | `notification_data` - `notifications` | RabbitMQ |
| **document-service** | ADMIN-only upload / list / fetch / delete of policy documents (PDF, DOCX, TXT, MD; ≤10 MB) with metadata (uploader, upload date, SHA-256) | Azure Blob container `bank-policies` | Azure Blob |
| **ai-assistant-service** | `/ai/chat`, `/ai/explain-transactions`, `/ai/ingest`, RAG pipeline, versioned prompts, guardrails, function calling, audit, escalations, usage/cost | Qdrant collection `bank_policies` + `ai_data` - `audit`, `escalations`, `ingested_documents`, `audit.jsonl` | Azure OpenAI, Blob, Qdrant, account-, transaction-service |

**No shared database.** Each service has its own SQLite file on its own Docker volume and no service opens another
service's file. Cross-service data is obtained only through REST APIs or events. If two services shared a database,
a schema change in one would break the other, they could not be deployed or scaled independently, and the ownership
of invariants such as "balance never negative" would be ambiguous. SQLite is used for portability of the prototype;
each store can be swapped for its own PostgreSQL instance without touching other services.

Service-to-service endpoints live under `/internal/*`, require the `X-Internal-Key` shared secret, and are blocked at
the gateway (404), so only containers on the private Compose network can reach them.

## 3. Cross-cutting rules (implemented in every service's `common.py`)

* **REST with timeouts.** `call_service()` uses explicit timeouts (5 s default, 8 s for money movement). Transport
  failures map to `503 UPSTREAM_UNAVAILABLE` / `504 UPSTREAM_TIMEOUT`; downstream structured errors are propagated
  with their status.
* **Structured JSON errors** - every failure (validation, auth, business, unexpected) returns
  `{"error": {"code", "message", "status", "details?"}, "service", "correlation_id"}`. Validation errors never
  echo the submitted value (prevents reflecting PII).
* **Correlation ID** - the gateway accepts or generates `X-Correlation-ID`; each service's middleware stores it in a
  context variable, writes it on every JSON log line, forwards it on every outbound REST call, stamps it on events and
  audit rows, and echoes it in the response header. One ID therefore traces a request across gateway → transaction →
  account → RabbitMQ → notification, or gateway → AI → Azure OpenAI → transaction.
* **`/health`** on every service, checking its own dependencies (DB, broker connection, Qdrant, configuration); Compose
  health checks use it for startup ordering.

## 4. Core banking flows

### 4.1 Transfer (B4) - atomic and idempotent

```mermaid
sequenceDiagram
    participant C as Client
    participant G as Gateway
    participant T as transaction-service
    participant A as account-service
    participant Q as RabbitMQ
    participant N as notification-service
    C->>G: POST /transactions/transfer {from,to,amount,requestId}
    G->>T: (JWT validated, correlation id)
    T->>T: requestId seen? COMPLETED → return stored result
    T->>A: GET /internal/accounts/{from} (ownership check → 403)
    T->>T: INSERT transfers(requestId, PENDING)
    T->>A: POST /internal/operations {op_id: transfer:requestId}
    A->>A: BEGIN IMMEDIATE; op_id seen? → replay<br/>check funds; debit + credit; record op; COMMIT
    A-->>T: balances
    T->>T: ONE local txn: transfer=COMPLETED + 2 ledger rows + outbox row
    T-->>C: 201 {from_balance, to_balance}
    T--)Q: relay publishes outbox row (async)
    Q--)N: transfer.completed → notifications for sender + receiver
```

* **Atomicity** - both balance updates happen inside one SQLite `BEGIN IMMEDIATE` transaction in account-service,
  the owner of balances; a `CHECK(balance_cents >= 0)` constraint is the last line of defence.
* **Idempotency at two levels** - `requestId` is the primary key of `transfers` (a repeat returns the stored result
  with `idempotent_replay: true`; reuse with a different body → 409), and account-service de-duplicates by
  `op_id`, so even a crash or timeout between the two services cannot double-debit: a retry of a `PENDING` transfer
  replays the same operation.
* **Event without waiting (B6)** - the outbox row is committed together with the transfer; a background relay
  publishes it with publisher confirms. If RabbitMQ is down, the transfer still succeeds and the event is published
  when the broker returns. If notification-service is down, the durable queue keeps the persistent message until it
  restarts; the consumer is idempotent (`UNIQUE(event_id, user_id)`), and poison messages go to a dead-letter queue.

### 4.2 Statement (B5) and access control (B7)

The ledger stores one row per account movement with `balance_after`, so a statement is a simple indexed query, newest
first, each row carrying its running balance; `from`/`to` accept `YYYY-MM-DD` (inclusive) or ISO timestamps. Every
account-scoped endpoint compares the JWT subject with the account owner returned by account-service and returns
**403** otherwise; the AI tool path re-uses the same check with the caller's own token.

## 5. Generative AI architecture

### 5.1 Ingestion (Blob → vectors)

```mermaid
flowchart LR
    adm[ADMIN] -->|POST /documents| ds[document-service] --> blob[(Blob: bank-policies)]
    adm -->|POST /ai/ingest| ing[ai-assistant-service ingestion]
    blob -->|list + etag| ing
    ing -->|unchanged etag/SHA? skip| ing
    ing -->|download + extract per page<br/>PDF pages · DOCX page breaks · TXT 'Page N'| ext[pages]
    ext -->|tiktoken o200k, 300-token window, 50 overlap| ch[chunks + metadata]
    ch -->|batch of 16| emb[Azure OpenAI embeddings]
    emb -->|delete old points for blob, upsert deterministic IDs| qd[(Qdrant bank_policies)]
```

Chunk metadata: `document_name`, `blob_path`, `page` (or page range), `chunk_id`, `chunk_index`, `token_count`,
`upload_date`, `content_sha256`, `chunk_size`, `chunk_overlap`. Re-ingestion is incremental and duplicate-free:
unchanged blobs (same etag or SHA-256 and same chunk settings) are skipped; changed blobs have all their points deleted
before the new ones are written; deleted blobs are removed; point IDs are `uuid5(collection|blob|sha|index)`.

### 5.2 Query (`POST /ai/chat`)

1. Per-user rate limit (10/min) → 429 + `Retry-After`.
2. Input size limit (2,000 chars / 500 tokens) → 413.
3. PII masking (card with Luhn, Aadhaar, phone, e-mail, PAN) - from here on only masked text is used, logged or stored.
4. Guardrails: injection → block; "talk to a human" → escalation ticket; other customer's data / action / investment
   advice / off-topic → refusal. Own-transaction intent → function-calling flow (5.3).
5. Embed masked question → Qdrant top-k=4 → keep hits with cosine ≥ 0.43 (chosen from the measured score gap; optional multi-query retrieval for multi-part questions is implemented but off - E1b). **None pass → "I could not find this in
   the bank's documents", no model call.**
6. Build messages from `prompts/rag_answer/v3.yaml` (system + 2 few-shot + context blocks `[S1] document | page`).
7. Azure OpenAI chat with `response_format=json_object`; retries for 429/5xx/timeouts; content-filter handling.
8. Validate `{found, answer, sources[], confidence}` with Pydantic (one repair attempt).
9. Grounding: cited IDs must map to retrieved chunks - otherwise not-found. Output PII masking; canary leak check.
10. Confidence < 0.5 → answer + escalation ticket. Disclaimer, usage, sources (document + page) returned; audit row written.

### 5.3 Function calling (`get_recent_transactions`)

The model receives only the list of the caller's own account IDs. It must call the tool; the service validates the
tool name, JSON arguments and ownership (`account_id ∈ caller's accounts`), then calls transaction-service with the
**caller's** JWT (which re-checks ownership), masks counterparty account numbers and returns the rows as a `tool`
message. Compared with pasting data into the prompt, this (a) keeps the authorisation decision in code, not in the
model, (b) fetches only the minimum data needed, and (c) leaves an auditable trace (`tool_calls` in response and audit).

## 6. Deployment

* One Dockerfile per service (Python 3.12-slim, non-root user, `HEALTHCHECK`), one `docker-compose.yml`.
* Startup ordering through `depends_on: condition: service_healthy` - RabbitMQ/Qdrant → auth/customer → account →
  transaction/notification → AI → gateway.
* Configuration only through environment variables; secrets in a git-ignored `.env`; `.env.example` has placeholders.
  Compose refuses to start if `JWT_SECRET`, `INTERNAL_SERVICE_KEY` or `ADMIN_PASSWORD` are missing.
* Only ports 8080 (gateway), 15672 (RabbitMQ console) and 6333 (Qdrant dashboard) are published.

### Moving to a managed environment (e.g. Azure Container Apps / AKS)

| Concern | Compose prototype | Managed target |
|---|---|---|
| Secrets | `.env` file | Azure Key Vault + managed identity (no keys for OpenAI/Blob; RBAC "Cognitive Services OpenAI User", "Storage Blob Data Reader" for AI, "Contributor" for document-service) |
| Data | SQLite per service | Azure Database for PostgreSQL per service (or schema-per-service with separate credentials) |
| Messaging | RabbitMQ container | Azure Service Bus topics (same outbox pattern) |
| Vector DB | Qdrant container | Qdrant cluster / Azure AI Search |
| Gateway | FastAPI gateway | Azure API Management (JWT validation, quotas) or Front Door + APIM |
| Scaling | single replica | HPA / KEDA; in-memory rate limiters move to Redis |
| Monitoring | JSON logs + correlation IDs | OpenTelemetry → Application Insights / Log Analytics; alerts on 5xx, LLM 429s, guardrail blocks, token spend |
