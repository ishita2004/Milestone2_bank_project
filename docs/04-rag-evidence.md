# 04 - RAG Pipeline and Evidence

## Pipeline summary

| Stage | Implementation |
|---|---|
| Document store | Azure Blob Storage, storage account `ishitabankrag23459`, container **`bank-policies`** (private, TLS 1.2+) |
| Upload | `POST /documents` (ADMIN) via document-service; metadata `uploaded_by`, `upload_date`, `sha256` |
| Documents | `savings-account-terms.pdf` (3 pages), `fees-and-charges-schedule.pdf` (2), `personal-loan-eligibility-policy.docx` (2), `card-dispute-procedure.txt` (2), `privacy-policy.txt` (2); demo upload `fixed-deposit-rates.txt` (2) |
| Extraction | PDF per page (pypdf); DOCX split on explicit page breaks; TXT on form feeds or `Page N` markers |
| Chunking | `tiktoken` `o200k_base`, sliding window 300 tokens with 50-token overlap across the whole document; each chunk records page or page range |
| Metadata | document name, blob path, page, page_start/end, chunk ID (`<blob>#0003`), chunk index, token count, upload date, SHA-256, chunk settings |
| Embeddings | Azure OpenAI `text-embedding-3-small` deployment, batches of 16, token usage logged |
| Vector DB | Qdrant 1.13 (container), collection `bank_policies`, cosine distance, keyword index on `document_name` |
| Re-ingestion | `POST /ai/ingest` - skip unchanged (etag/SHA-256), delete-then-upsert changed, remove deleted; deterministic point IDs ⇒ no duplicates |
| Retrieval | Embed masked question → top-k 4 → similarity threshold 0.40 |
| No-hit behaviour | Nothing ≥ threshold ⇒ "I could not find this in the bank's documents." and **no model call** (audit outcome `NOT_FOUND_BELOW_THRESHOLD`) |
| Answer | `rag_answer@v3`, JSON `{found, answer, sources, confidence}`, sources validated against retrieved chunk IDs; response lists document + page + score |

## Evidence files (regenerate with `python scripts/seed_documents.py` and `python scripts/collect_evidence.py`)

| Evidence required by the brief | File |
|---|---|
| Blob container contents | `docs/evidence/blob-documents.json` + screenshot of the container in the Azure portal (`docs/evidence/blob-container.png`) |
| Ingestion logs | `docs/evidence/ingestion-report.json`; container logs: `docker compose logs ai-assistant-service \| findstr "document ingested"` |
| Vector DB collection with chunk count | `docs/evidence/vector-db-stats.json`; Qdrant dashboard http://localhost:6333/dashboard |
| Ten test questions with cited answers | `docs/evidence/rag-test-answers.md` (Q01-Q10) |
| At least two "not found" answers | `docs/evidence/rag-test-answers.md` (Q11 share price, Q12 home-loan rate) |
| Re-ingestion without duplicates | second `POST /ai/ingest` reports all documents `unchanged` and the same `total_chunks_in_collection` |

## How to see re-ingestion in action

```powershell
python scripts/seed_documents.py                 # 5 documents -> new
# edit a sentence in sample-docs/privacy-policy.txt, then
python scripts/seed_documents.py                 # privacy-policy.txt -> updated, others unchanged, count stable
```
