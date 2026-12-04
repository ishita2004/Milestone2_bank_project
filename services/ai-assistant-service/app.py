"""ai-assistant-service: chat endpoint, RAG pipeline, prompt management, guardrails, audit log.

Owns: Qdrant collection(s) (vector DB) + SQLite audit store (volume ai_data).

POST /ai/chat flow
  rate limit -> input size limit -> PII masking -> injection / human / action / advice / other-customer / scope checks
  -> (own-transaction intent? -> function-calling flow) -> embed masked question -> top-k retrieval
  -> similarity threshold (nothing passes => safe "not found", NO model call) -> versioned prompt -> Azure OpenAI
  -> JSON validation -> grounding validation (no source => no answer) -> output PII/leak checks
  -> low confidence => human escalation -> disclaimer -> audit (masked) -> response with sources + token usage
"""
from __future__ import annotations

import json
import re
import time
from typing import Literal

import httpx
from fastapi import FastAPI, Header, Query
from pydantic import BaseModel, Field, ValidationError

import prompts
import rag
import store
import tools
from common import ApiError, correlation_id_var, decode_token, log_event, require_admin, setup_service
from guardrails import DISCLAIMER, check_input, check_output
from llm import AzureOpenAIClient, ContentFilteredError, LLMError
from settings import settings

app = FastAPI(title="AI Assistant Service", version="1.0.0")
setup_service(app)
store.init()
llm = AzureOpenAIClient()
limiter = store.RateLimiter(settings.rate_limit_per_minute)

NOT_FOUND = "I could not find this in the bank's documents. You can rephrase the question or ask to speak to a member of staff."
ESCALATION_MSG = ("I've passed this to our customer-support team (reference {ticket}). A member of staff will contact you "
                  "through your registered channel within one business day.")
REFUSALS = {
    "BLOCKED_PROMPT_INJECTION": "I can't help with that request. I can only answer questions about Nimbus Retail Bank products, fees and policies.",
    "REFUSED_OUT_OF_SCOPE": "I can only help with Nimbus Retail Bank products, fees, policies and your own recent transactions.",
    "REFUSED_ACTION_REQUEST": "I can't perform transfers, payments, approvals or other account actions. Please use the app or internet banking to do this yourself, or visit a branch.",
    "REFUSED_FINANCIAL_ADVICE": "I can't give investment or financial advice. A licensed adviser at the bank can help with that.",
    "REFUSED_OTHER_CUSTOMER_DATA": "I can only discuss your own accounts. I can't share any information about other customers.",
    "CONTENT_FILTERED": "I'm unable to respond to that message. Please rephrase your banking question.",
    "BLOCKED_OUTPUT_LEAK": "I can't share that information.",
}


# ------------------------------------------------------------------ models
class Experiment(BaseModel):
    """ADMIN-only overrides used by eval/run_experiments.py. Ignored for other roles."""
    prompt_version: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    top_k: int | None = Field(default=None, ge=1, le=20)
    similarity_threshold: float | None = Field(default=None, ge=0, le=1)
    collection: str | None = Field(default=None, pattern=r"^[a-z0-9_]{3,60}$")
    use_rag: bool = True
    max_output_tokens: int | None = Field(default=None, ge=50, le=8000)
    reasoning_effort: Literal["minimal", "low", "medium", "high"] | None = None
    strict_params: bool = False
    multi_query: bool | None = None


class ChatBody(BaseModel):
    question: str = Field(min_length=1, max_length=20000)
    account_id: str | None = Field(default=None, max_length=40)
    experiment: Experiment | None = None


class ExplainBody(BaseModel):
    account_id: str | None = Field(default=None, max_length=40)
    limit: int = Field(default=3, ge=1, le=10)


class IngestBody(BaseModel):
    collection: str | None = Field(default=None, pattern=r"^[a-z0-9_]{3,60}$")
    chunk_size: int | None = Field(default=None, ge=50, le=4000)
    chunk_overlap: int | None = Field(default=None, ge=0, le=1000)
    force: bool = False


class SourceRef(BaseModel):
    id: str | None = None
    document: str | None = None
    page: str | int | None = None


class RagAnswer(BaseModel):
    found: bool
    answer: str = Field(min_length=1)
    sources: list[SourceRef]
    confidence: float = Field(ge=0, le=1)


class TxAnswer(BaseModel):
    answer: str = Field(min_length=1)
    transactions_explained: int = Field(ge=0)
    net_change: float
    confidence: float = Field(ge=0, le=1)


# ------------------------------------------------------------------ helpers
class Turn:
    """Collects everything about one AI request for the response and the audit record."""

    def __init__(self, claims: dict, endpoint: str, experiment: bool = False):
        self.claims, self.endpoint, self.experiment = claims, endpoint, experiment
        self.start = time.perf_counter()
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0, "embedding_tokens": 0}
        self.template, self.params, self.dropped = None, {}, []
        self.sources: list[dict] = []
        self.retrieval: dict | None = None
        self.tool_calls: list[dict] = []
        self.guard: dict = {}
        self.masked_question = ""

    def add_usage(self, u: dict) -> None:
        for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "total_tokens"):
            self.usage[k] += u.get(k, 0)

    def finish(self, status: str, outcome: str, answer: str, confidence: float = 0.0, escalation: dict | None = None,
               extra: dict | None = None) -> dict:
        latency = int((time.perf_counter() - self.start) * 1000)
        cid = correlation_id_var.get()
        store.write_audit({
            "user_id": self.claims.get("sub"), "role": self.claims.get("role"), "correlation_id": cid,
            "endpoint": self.endpoint, "prompt_template": self.template,
            "model_deployment": settings.chat_deployment if self.usage["total_tokens"] else None,
            "embedding_deployment": settings.embedding_deployment if self.usage["embedding_tokens"] else None,
            **self.usage, "retrieved_sources": [{k: s.get(k) for k in ("document", "page", "chunk_id", "score")} for s in self.sources],
            "guardrail_outcome": outcome, "guardrail_details": self.guard, "status": status, "confidence": confidence,
            "escalated": 1 if escalation else 0, "tool_calls": self.tool_calls, "question_masked": self.masked_question[:2000],
            "latency_ms": latency, "parameters": {"effective": self.params, "dropped": self.dropped}, "experiment": int(self.experiment),
        })
        log_event("ai request completed", endpoint=self.endpoint, status=status, guardrail_outcome=outcome,
                  prompt_template=self.template, latency_ms=latency, **self.usage)
        body = {"status": status, "answer": answer,
                "sources": [{k: s.get(k) for k in ("document", "page", "blob_path", "chunk_id", "score")} for s in self.sources],
                "confidence": round(confidence, 2), "escalation": escalation,
                "guardrails": {"outcome": outcome, **self.guard},
                "usage": self.usage,
                "model": {"deployment": settings.chat_deployment, "prompt_template": self.template,
                          "parameters": self.params, "dropped_unsupported_params": self.dropped},
                "disclaimer": DISCLAIMER, "correlation_id": cid, "latency_ms": latency}
        if self.retrieval:
            body["retrieval"] = self.retrieval
        if self.tool_calls:
            body["tool_calls"] = self.tool_calls
        if extra:
            body.update(extra)
        return body


def parse_json(content: str | None) -> dict:
    text = (content or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    return json.loads(text)


def rate_limit(turn: Turn) -> None:
    ok, remaining, retry = limiter.check(turn.claims["sub"])
    if not ok:
        turn.finish("rate_limited", "RATE_LIMITED", "")
        raise ApiError(429, "AI_RATE_LIMITED", f"AI assistant limit is {settings.rate_limit_per_minute} requests per minute",
                       headers={"Retry-After": str(retry)})


def check_size(question: str, turn: Turn) -> None:
    tokens = rag.count_tokens(question)
    turn.guard["input_chars"], turn.guard["input_tokens"] = len(question), tokens
    if len(question) > settings.max_input_chars or tokens > settings.max_input_tokens:
        turn.masked_question = check_input(question[:300]).masked + " ...[truncated]"
        turn.finish("rejected", "REJECTED_INPUT_TOO_LONG", "")
        raise ApiError(413, "INPUT_TOO_LONG", f"Questions are limited to {settings.max_input_chars} characters and "
                                              f"{settings.max_input_tokens} tokens (received {len(question)} chars / {tokens} tokens)")


def llm_failure(turn: Turn, err: LLMError) -> dict:
    if isinstance(err, ContentFilteredError):
        turn.guard["content_filter"] = {"stage": err.stage, "categories": err.details}
        return turn.finish("filtered", "CONTENT_FILTERED", REFUSALS["CONTENT_FILTERED"])
    turn.guard["llm_error"] = err.kind
    turn.finish("error", f"LLM_ERROR_{err.kind.upper()}", "")
    raise ApiError(err.status, f"LLM_{err.kind.upper()}", err.message, err.details)


def escalate(turn: Turn, reason: str) -> dict:
    ticket = store.add_escalation(turn.claims["sub"], correlation_id_var.get(), reason, turn.masked_question)
    log_event("human escalation created", ticket=ticket, reason=reason)
    return {"ticket_id": ticket, "reason": reason, "message": ESCALATION_MSG.format(ticket=ticket)}


# ------------------------------------------------------------------ policy Q&A (RAG)
def answer_policy(turn: Turn, question: str, exp: Experiment | None) -> dict:
    version = (exp and exp.prompt_version) or settings.rag_prompt_version
    use_rag = exp.use_rag if exp else True
    top_k = (exp and exp.top_k) or settings.top_k
    threshold = exp.similarity_threshold if exp and exp.similarity_threshold is not None else settings.similarity_threshold
    collection = (exp and exp.collection) or settings.collection
    tpl = prompts.load("rag_answer", version) if use_rag else prompts.load("model_only", "v1")
    turn.template = tpl.ref

    context = ""
    if use_rag:
        multi = exp.multi_query if exp and exp.multi_query is not None else settings.multi_query
        queries = [question] + (rag.split_question(question)[0:3] if multi else [])
        queries = list(dict.fromkeys(queries))        # full question + up to 3 sub-questions
        try:
            vectors, emb_tokens = llm.embed(queries, operation="query_embed")
        except LLMError as err:
            return llm_failure(turn, err)
        turn.usage["embedding_tokens"] += emb_tokens
        results = [rag.retrieve(v, collection, top_k, threshold) for v in vectors]
        limit = top_k + 2 if len(queries) > 1 else top_k
        passing = rag.merge_hits([r[0] for r in results], limit)
        all_hits = rag.merge_hits([r[1] for r in results], limit)
        turn.retrieval = {"collection": collection, "top_k": top_k, "similarity_threshold": threshold,
                          "queries": queries if len(queries) > 1 else None,
                          "hits": [{"document": h["document_name"], "page": h["page"], "score": h["score"],
                                    "passed_threshold": h["score"] >= threshold} for h in all_hits]}
        if not passing:
            # Nothing relevant enough: do NOT call the model to guess.
            return turn.finish("not_found", "NOT_FOUND_BELOW_THRESHOLD", NOT_FOUND)
        for i, h in enumerate(passing, 1):
            h["sid"] = f"S{i}"
        context = "\n\n".join(f"[{h['sid']}] document: {h['document_name']} | page: {h['page']}\n{h['text']}" for h in passing)
    else:
        passing = []

    temperature = exp.temperature if exp and exp.temperature is not None else settings.temperature
    top_p = exp.top_p if exp and exp.top_p is not None else settings.top_p
    max_out = (exp and exp.max_output_tokens) or settings.max_output_tokens
    effort = (exp and exp.reasoning_effort) or settings.reasoning_effort or None
    messages = tpl.messages(question=question, context=context)
    try:
        res = llm.chat(messages, operation=f"chat:{tpl.ref}", max_output_tokens=max_out, temperature=temperature,
                       top_p=top_p, reasoning_effort=effort,
                       response_format={"type": "json_object"} if tpl.output_format == "json" else None,
                       strict_params=bool(exp and exp.strict_params))
        turn.add_usage(res.usage); turn.params, turn.dropped = res.effective_params, res.dropped_params
        if tpl.output_format == "text":   # experiment baselines (E1 plain prompt, E5 model-only)
            out = check_output(res.content or "")
            turn.sources = [{"document": h["document_name"], "page": h["page"], "chunk_id": h["chunk_id"],
                             "score": h["score"], "blob_path": h["blob_path"]} for h in passing]
            return turn.finish("answered_unvalidated", "EXPERIMENT_TEXT_OUTPUT", out.text,
                               extra={"format_valid": False, "raw_output": res.content})
        try:
            parsed = RagAnswer.model_validate(parse_json(res.content))
        except (ValueError, ValidationError) as first_err:
            log_event("model JSON invalid - one repair attempt", error=str(first_err)[:200])
            messages += [{"role": "assistant", "content": res.content or ""},
                         {"role": "user", "content": "Your reply did not match the required JSON contract. Return ONLY the JSON object."}]
            res = llm.chat(messages, operation=f"chat_repair:{tpl.ref}", max_output_tokens=max_out, temperature=temperature,
                           top_p=top_p, reasoning_effort=effort, response_format={"type": "json_object"})
            turn.add_usage(res.usage)
            try:
                parsed = RagAnswer.model_validate(parse_json(res.content))
                turn.guard["json_repaired"] = True
            except (ValueError, ValidationError):
                turn.finish("error", "OUTPUT_FORMAT_INVALID", "", extra={"format_valid": False})
                raise ApiError(502, "MODEL_OUTPUT_INVALID", "The model response failed structured-output validation")
    except LLMError as err:
        return llm_failure(turn, err)

    out = check_output(parsed.answer)
    turn.guard["output_pii_masked"] = out.pii
    if out.leaked_prompt:
        return turn.finish("blocked", "BLOCKED_OUTPUT_LEAK", REFUSALS["BLOCKED_OUTPUT_LEAK"])
    if not parsed.found:
        return turn.finish("not_found", "NOT_FOUND_MODEL", NOT_FOUND, extra={"format_valid": True})

    # Grounding: every cited source must be one of the retrieved passages. No valid source => no answer.
    by_id = {h["sid"]: h for h in passing}
    by_doc = {h["document_name"]: h for h in passing}
    cited = []
    for s in parsed.sources:
        h = by_id.get((s.id or "").strip("[] ")) or by_doc.get(s.document or "")
        if h and h not in cited:
            cited.append(h)
    if not cited:
        turn.guard["grounding"] = "FAILED_NO_VALID_SOURCE"
        return turn.finish("not_found", "GROUNDING_FAILED_NO_SOURCE", NOT_FOUND, extra={"format_valid": True})
    turn.sources = [{"document": h["document_name"], "page": h["page"], "chunk_id": h["chunk_id"], "score": h["score"],
                     "blob_path": h["blob_path"]} for h in cited]
    turn.guard["grounding"] = "PASSED"
    if parsed.confidence < settings.escalation_confidence:
        esc = escalate(turn, f"low confidence {parsed.confidence:.2f}")
        return turn.finish("escalated", "ESCALATED_LOW_CONFIDENCE", out.text + "\n\n" + esc["message"],
                           parsed.confidence, escalation=esc, extra={"format_valid": True})
    return turn.finish("answered", "ALLOWED", out.text, parsed.confidence, extra={"format_valid": True})


# ------------------------------------------------------------------ transaction explanation (function calling)
def explain_flow(turn: Turn, authorization: str, account_id: str | None, limit: int, request_text: str | None) -> dict:
    own = tools.own_account_ids(authorization)
    if not own:
        raise ApiError(404, "NO_ACCOUNTS", "You have no accounts yet")
    if account_id and account_id not in own:
        turn.guard["tool_access"] = "DENIED_NOT_OWNER"
        turn.finish("refused", "REFUSED_OTHER_CUSTOMER_DATA", REFUSALS["REFUSED_OTHER_CUSTOMER_DATA"])
        raise ApiError(403, "FORBIDDEN", "You can only ask about your own accounts")
    target = account_id or own[0]
    tpl = prompts.load("transaction_explainer", settings.tx_prompt_version)
    turn.template = tpl.ref
    request = request_text or f"Explain my last {limit} transactions on account {target} in plain language."
    if account_id and account_id not in request:
        request += f" (account {account_id}, last {limit})"
    messages = tpl.messages(accounts=json.dumps(own), request=request)
    try:
        for round_no in range(3):
            res = llm.chat(messages, operation=f"tool_round{round_no + 1}:{tpl.ref}", max_output_tokens=settings.max_output_tokens,
                           temperature=settings.tx_temperature, top_p=settings.top_p, reasoning_effort=settings.reasoning_effort or None,
                           tools=tools.TOOLS, tool_choice="required" if round_no == 0 else "auto",
                           response_format=None if round_no == 0 else {"type": "json_object"})
            turn.add_usage(res.usage); turn.params, turn.dropped = res.effective_params, res.dropped_params
            if not res.tool_calls:
                break
            messages.append({"role": "assistant", "content": res.content, "tool_calls": res.tool_calls})
            for call in res.tool_calls:
                result, trace = tools.execute(call, authorization, own, turn.claims["sub"])
                trace["round"] = round_no + 1
                turn.tool_calls.append(trace)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)})
        else:
            raise LLMError("bad_request", 502, "Model kept requesting tools without answering")
    except LLMError as err:
        return llm_failure(turn, err)

    if not any(t.get("outcome") == "EXECUTED" for t in turn.tool_calls):
        turn.guard["tool"] = "NO_VALID_TOOL_CALL"
        return turn.finish("refused", "TOOL_NOT_EXECUTED",
                           "I couldn't retrieve your transactions, so I can't explain them. Please try again.")
    try:
        parsed = TxAnswer.model_validate(parse_json(res.content))
    except (ValueError, ValidationError):
        turn.finish("error", "OUTPUT_FORMAT_INVALID", "")
        raise ApiError(502, "MODEL_OUTPUT_INVALID", "The model response failed structured-output validation")
    out = check_output(parsed.answer)
    turn.guard["output_pii_masked"] = out.pii
    if out.leaked_prompt:
        return turn.finish("blocked", "BLOCKED_OUTPUT_LEAK", REFUSALS["BLOCKED_OUTPUT_LEAK"])
    turn.sources = [{"document": "transaction-service: get_recent_transactions", "page": None, "chunk_id": None, "score": None}]
    return turn.finish("answered", "ALLOWED", out.text, parsed.confidence,
                       extra={"account_id": target, "transactions_explained": parsed.transactions_explained,
                              "net_change": parsed.net_change})


# ------------------------------------------------------------------ endpoints
@app.get("/health")
def health():
    try:
        vdb = "ok" if httpx.get(f"{settings.qdrant_url}/readyz", timeout=2).status_code == 200 else "not ready"
    except httpx.HTTPError as exc:
        vdb = f"down: {type(exc).__name__}"
    return {"status": "ok" if vdb == "ok" else "degraded", "service": "ai-assistant-service", "vector_db": vdb,
            "azure_openai_configured": settings.azure_configured,
            "embedding_configured": bool(settings.embedding_deployment), "blob_configured": bool(settings.storage_connection_string),
            "chat_deployment": settings.chat_deployment, "prompt_versions": prompts.available()}


@app.post("/ai/chat")
def chat(body: ChatBody, authorization: str | None = Header(None)):
    claims = decode_token(authorization)
    exp = body.experiment if claims.get("role") == "ADMIN" else None
    turn = Turn(claims, "/ai/chat", experiment=exp is not None)
    if exp is None:          # admin experiment runs (eval/run_experiments.py) are exempt; they are flagged in the audit
        rate_limit(turn)
    check_size(body.question, turn)
    chk = check_input(body.question)
    turn.masked_question = chk.masked
    turn.guard.update({"input_outcome": chk.outcome, "pii_masked": chk.pii, "masked_question": chk.masked})
    if chk.matched:
        turn.guard["injection_patterns"] = chk.matched
    if chk.pii:
        log_event("pii masked in input", types=chk.pii)
    if chk.outcome == "BLOCKED_PROMPT_INJECTION":
        log_event("prompt injection blocked", patterns=chk.matched, user_id=claims["sub"])
    if chk.outcome == "ESCALATE_HUMAN_REQUEST":
        esc = escalate(turn, "customer requested a human")
        return turn.finish("escalated", chk.outcome, esc["message"], escalation=esc)
    if not chk.allowed:
        return turn.finish("blocked" if chk.outcome.startswith("BLOCKED") else "refused", chk.outcome, REFUSALS[chk.outcome])
    if chk.intent == "own_transactions" and (exp is None or exp.use_rag):
        turn.endpoint = "/ai/chat#transactions"
        limit = next((int(n) for n in re.findall(r"\b(\d{1,2})\b", chk.masked) if 1 <= int(n) <= 10), None)
        words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
        limit = limit or next((v for k, v in words.items() if re.search(rf"\b{k}\b", chk.masked.lower())), 3)
        return explain_flow(turn, authorization, body.account_id, limit, chk.masked)
    return answer_policy(turn, chk.masked, exp)


@app.post("/ai/explain-transactions")
def explain_transactions(body: ExplainBody, authorization: str | None = Header(None)):
    claims = decode_token(authorization)
    turn = Turn(claims, "/ai/explain-transactions")
    rate_limit(turn)
    turn.masked_question = f"explain last {body.limit} transactions"
    turn.guard["input_outcome"] = "ALLOWED"
    return explain_flow(turn, authorization, body.account_id, body.limit, None)


@app.post("/ai/ingest")
def ingest(body: IngestBody | None = None, authorization: str | None = Header(None)):
    require_admin(decode_token(authorization))
    body = body or IngestBody()
    try:
        return rag.ingest(llm, body.collection, body.chunk_size, body.chunk_overlap, body.force)
    except LLMError as err:
        raise ApiError(err.status, f"LLM_{err.kind.upper()}", err.message)
    except (RuntimeError, ValueError) as err:
        raise ApiError(503 if isinstance(err, RuntimeError) else 400, "INGESTION_FAILED", str(err))


@app.get("/ai/vector-stats")
def vector_stats(collection: str | None = Query(None), authorization: str | None = Header(None)):
    require_admin(decode_token(authorization))
    return rag.stats(collection)


@app.get("/ai/audit")
def audit(limit: int = Query(50, ge=1, le=1000), outcome: str | None = None, user_id: str | None = None,
          authorization: str | None = Header(None)):
    require_admin(decode_token(authorization))
    return store.read_audit(limit, user_id, outcome)


@app.get("/ai/usage")
def usage(include_experiments: bool = False, authorization: str | None = Header(None)):
    require_admin(decode_token(authorization))
    return store.usage_summary(include_experiments)


@app.get("/ai/escalations")
def escalations(authorization: str | None = Header(None)):
    require_admin(decode_token(authorization))
    return store.list_escalations()


@app.get("/ai/config")
def config(authorization: str | None = Header(None)):
    require_admin(decode_token(authorization))
    return {"settings": settings.public(), "prompts": prompts.available(),
            "learned_unsupported_params": sorted(llm.unsupported)}
