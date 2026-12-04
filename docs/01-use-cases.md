# 01 - Generative AI Use Cases for Nimbus Retail Bank

*Nimbus Retail Bank is a fictional bank created for this capstone; all policy documents in `sample-docs/` are original.*

## 1. Why generative AI here

Contact-centre data at retail banks is dominated by repetitive "what does it cost / what are the rules" questions and
"what is this transaction?" questions. Both are answerable from material the bank already owns (approved policy
documents and the customer's own ledger), which makes them good first use cases: the value is real, the source of
truth is clear, and the model never has to *decide* anything.

## 2. Candidate use cases

| # | Use case | Value to the bank / customer | Data needed | Risk if wrong | Decision |
|---|---|---|---|---|---|
| 1 | **Policy & product Q&A (RAG)** - answer fee, product and policy questions from approved documents with citations | 24x7 consistent answers, fewer branch/call-centre contacts, every answer traceable to a document page | Approved policy PDFs/DOCX/TXT in Azure Blob Storage (`bank-policies`) | Customer acts on a wrong fee/eligibility figure → complaints, mis-selling, regulatory exposure | **Implemented** |
| 2 | **Plain-language explanation of the customer's own recent transactions** (function calling) | Customers understand debits/credits without calling; reduces "unknown transaction" disputes | Authenticated customer's ledger, fetched through a tool scoped to their own accounts | Misstating an amount, or exposing another customer's data (privacy breach) | **Implemented** |
| 3 | Complaint / e-mail triage and summarisation for staff | Faster routing, shorter handling time | Inbound complaints, product taxonomy | Mis-routed or under-prioritised complaint (regulatory SLA breach) | Future |
| 4 | Agent-assist draft replies for contact-centre staff (human approves) | Staff productivity, consistent tone | Policy corpus + case history | Staff send an unverified wrong answer | Future (human-in-the-loop) |
| 5 | Fraud-alert explanation ("why was my card blocked?") | Clearer customer communication | Fraud-rule outputs, card events | Leaking fraud-rule logic to attackers | Not recommended yet |

## 3. Selected use cases (implemented in `ai-assistant-service`)

**(a) Policy & product Q&A via RAG** - `POST /ai/chat`. The question is masked for PII, checked by guardrails,
embedded, matched against chunks of the approved documents in Qdrant, and answered by Azure OpenAI *only* from the
retrieved passages. The response carries the document name and page of every source. If no passage passes the
similarity threshold, the service answers "I could not find this in the bank's documents" **without calling the model**.

**(b) Transaction explanation** - `POST /ai/explain-transactions` (or a chat question such as "explain my last three
transactions"). The model is given *no* transaction data up front; it must request the tool
`get_recent_transactions(account_id, limit)`. The service checks that the account belongs to the caller (JWT
identity), executes the call with the caller's own token, masks counterparty account numbers, and returns the rows to
the model, which writes the plain-language explanation.

## 4. What generative AI must NOT do in this bank

| Not allowed | How it is enforced |
|---|---|
| Move money, approve transfers, loans, limits or refunds | No write tools exist; action requests are refused by the input guardrail (`REFUSED_ACTION_REQUEST`) |
| Make or imply credit decisions ("you are eligible") | System prompt + loan policy text: eligibility is indicative only, decisions are made by the credit team |
| Give investment, tax or legal advice | Advice guardrail (`REFUSED_FINANCIAL_ADVICE`) + system-prompt refusal rule |
| Answer from general knowledge / guess numbers | Grounding rule, similarity threshold, "no source → no answer" validation |
| Reveal or discuss another customer's data | Tool ownership check + transaction-service 403 + `REFUSED_OTHER_CUSTOMER_DATA` guardrail |
| Reveal its instructions | Injection guardrail + system-prompt canary detection on output |
| Store or log raw personal data | PII masked before model, logs and audit |

Every response carries the disclaimer: *"AI-generated response for information only; it is not financial advice."*
