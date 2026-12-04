"""Azure OpenAI REST client (chat completions + embeddings).

Responsibilities
  * endpoint / key / deployment names come only from environment variables (settings.py)
  * token accounting: prompt, completion, reasoning and total tokens are read from the API `usage` field and
    logged for EVERY call
  * resilience: 429 (honours Retry-After / retry-after-ms), 5xx and timeouts are retried with exponential
    back-off + jitter; after the last attempt a typed LLMError is raised
  * safety: Azure content-filter rejections (prompt) and `finish_reason == content_filter` (completion) raise
    ContentFilteredError, which the API layer turns into a graceful message
  * model differences: reasoning models (e.g. gpt-5-nano) reject temperature/top_p. When the deployment
    answers "unsupported parameter/value", the parameter is dropped, remembered, and the call retried; the
    response reports the parameters that were actually applied.
"""
from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from common import log_event
from settings import Settings, settings as default_settings

OPTIONAL_PARAMS = ("temperature", "top_p", "reasoning_effort", "response_format", "max_completion_tokens", "tool_choice")


class LLMError(Exception):
    def __init__(self, kind: str, status: int, message: str, details: Any = None):
        super().__init__(message)
        self.kind, self.status, self.message, self.details = kind, status, message, details


class ContentFilteredError(LLMError):
    def __init__(self, stage: str, categories: Any = None):
        super().__init__("content_filtered", 400, f"Azure OpenAI content filter triggered on the {stage}", categories)
        self.stage = stage


class _UnsupportedParam(Exception):
    def __init__(self, param: str):
        self.param = param


@dataclass
class ChatResult:
    content: str | None
    tool_calls: list[dict]
    finish_reason: str
    usage: dict
    latency_ms: int
    attempts: int
    effective_params: dict
    dropped_params: list[str] = field(default_factory=list)
    message: dict = field(default_factory=dict)


def normalise_usage(raw: dict | None) -> dict:
    raw = raw or {}
    details = raw.get("completion_tokens_details") or {}
    return {"prompt_tokens": raw.get("prompt_tokens", 0), "completion_tokens": raw.get("completion_tokens", 0),
            "reasoning_tokens": details.get("reasoning_tokens", 0) or 0, "total_tokens": raw.get("total_tokens", 0)}


class AzureOpenAIClient:
    def __init__(self, s: Settings | None = None, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.s = s or default_settings
        self._http = httpx.Client(transport=transport, timeout=self.s.request_timeout_s)
        self._sleep = sleep
        self.unsupported: set[str] = set()   # learned per deployment at runtime

    # ------------------------------------------------------------------ transport + retry
    def _backoff(self, attempt: int, resp: httpx.Response | None = None) -> float:
        if resp is not None:
            ms = resp.headers.get("retry-after-ms")
            if ms and ms.replace(".", "").isdigit():
                return min(float(ms) / 1000, 30)
            ra = resp.headers.get("retry-after")
            if ra and ra.isdigit():
                return min(float(ra), 30)
        return min(2 ** attempt, 16) + random.uniform(0, 0.5)

    def _post(self, url: str, key: str, payload: dict, operation: str) -> tuple[dict, int]:
        last_kind, last_status, last_msg = "unavailable", 503, "Azure OpenAI unavailable"
        for attempt in range(self.s.max_retries + 1):
            resp = None
            try:
                resp = self._http.post(url, json=payload, headers={"api-key": key, "Content-Type": "application/json"})
            except httpx.TimeoutException:
                last_kind, last_status, last_msg = "timeout", 504, f"Azure OpenAI timed out after {self.s.request_timeout_s}s"
            except httpx.RequestError as exc:
                last_kind, last_status, last_msg = "unavailable", 503, f"Azure OpenAI unreachable: {type(exc).__name__}"
            else:
                if resp.status_code == 200:
                    return resp.json(), attempt + 1
                body = _json(resp)
                err = body.get("error") or {}
                code, message = err.get("code") or "", err.get("message") or resp.text[:300]
                if resp.status_code == 429:
                    last_kind, last_status, last_msg = "rate_limited", 429, "Azure OpenAI rate limit reached (429)"
                elif resp.status_code >= 500:
                    last_kind, last_status, last_msg = "unavailable", 503, f"Azure OpenAI server error {resp.status_code}"
                elif resp.status_code == 400 and (code == "content_filter" or
                                                  (err.get("innererror") or {}).get("code") == "ResponsibleAIPolicyViolation"):
                    raise ContentFilteredError("prompt", (err.get("innererror") or {}).get("content_filter_result"))
                elif resp.status_code == 400 and (code in ("unsupported_parameter", "unsupported_value")
                                                  or "not supported" in message.lower() or "unsupported" in message.lower()):
                    param = err.get("param") or next((p for p in OPTIONAL_PARAMS if p in message), None)
                    if param in OPTIONAL_PARAMS or param == "max_tokens":
                        raise _UnsupportedParam(param)
                    raise LLMError("bad_request", 502, f"Azure OpenAI rejected the request: {message}")
                else:  # 400/401/403/404: configuration problem - retrying will not help
                    raise LLMError("configuration", 502, f"Azure OpenAI error {resp.status_code}: {message}", {"code": code})
            if attempt < self.s.max_retries:
                wait = self._backoff(attempt, resp)
                log_event("llm retry", level=logging.WARNING, operation=operation, attempt=attempt + 1,
                          reason=last_kind, wait_s=round(wait, 2))
                self._sleep(wait)
        log_event("llm call failed", level=logging.ERROR, operation=operation, reason=last_kind)
        raise LLMError(last_kind, last_status, last_msg)

    # ------------------------------------------------------------------ chat
    def chat(self, messages: list[dict], *, operation: str, max_output_tokens: int, temperature: float | None = None,
             top_p: float | None = None, reasoning_effort: str | None = None, response_format: dict | None = None,
             tools: list[dict] | None = None, tool_choice: Any = None, strict_params: bool = False) -> ChatResult:
        if not self.s.azure_configured:
            raise LLMError("configuration", 503, "Azure OpenAI is not configured (endpoint, key, chat deployment)")
        url = f"{self.s.endpoint}/openai/deployments/{self.s.chat_deployment}/chat/completions?api-version={self.s.api_version}"
        requested = {"temperature": temperature, "top_p": top_p, "reasoning_effort": reasoning_effort,
                     "response_format": response_format, "max_completion_tokens": max_output_tokens, "tool_choice": tool_choice}
        dropped: list[str] = []
        budget_retry_done = False
        start = time.perf_counter()
        for _ in range(8):
            payload: dict[str, Any] = {"messages": messages}
            if tools:
                payload["tools"] = tools
            for k, v in requested.items():
                if v is None:
                    continue
                if k in self.unsupported and not (strict_params and k in ("temperature", "top_p")):
                    if k not in dropped:
                        dropped.append(k)        # learned earlier: report it on every response
                    continue
                payload[k] = v
            if "max_completion_tokens" in self.unsupported:
                payload["max_tokens"] = max_output_tokens
            try:
                data, attempts = self._post(url, self.s.api_key, payload, operation)
            except _UnsupportedParam as up:
                if strict_params and up.param in ("temperature", "top_p"):
                    raise LLMError("unsupported_parameter", 400, f"Deployment does not support '{up.param}'", {"param": up.param})
                if up.param in self.unsupported or up.param == "max_tokens":
                    raise LLMError("bad_request", 502, f"Deployment rejected parameter {up.param}")
                self.unsupported.add(up.param)
                dropped.append(up.param)
                log_event("llm parameter unsupported by deployment - dropped", level=logging.WARNING,
                          operation=operation, param=up.param, deployment=self.s.chat_deployment)
                continue
            choice = (data.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            finish = choice.get("finish_reason") or ""
            usage = normalise_usage(data.get("usage"))
            effective = {k: v for k, v in payload.items() if k not in ("messages", "tools", "response_format")}
            latency = int((time.perf_counter() - start) * 1000)
            log_event("llm usage", operation=operation, deployment=self.s.chat_deployment, **usage,
                      finish_reason=finish, latency_ms=latency, attempts=attempts, params=effective)
            if finish == "content_filter":
                raise ContentFilteredError("completion", choice.get("content_filter_results"))
            if finish == "length" and not msg.get("content") and not msg.get("tool_calls") and not budget_retry_done:
                # Reasoning models spend completion tokens on hidden reasoning first; one retry with a larger budget.
                budget_retry_done = True
                requested["max_completion_tokens"] = max_output_tokens = max_output_tokens * 2
                log_event("llm output budget exhausted by reasoning tokens - retrying with larger budget",
                          level=logging.WARNING, operation=operation, new_budget=max_output_tokens)
                continue
            return ChatResult(content=msg.get("content"), tool_calls=msg.get("tool_calls") or [], finish_reason=finish,
                              usage=usage, latency_ms=latency, attempts=attempts, effective_params=effective,
                              dropped_params=dropped, message=msg)
        raise LLMError("bad_request", 502, "Could not find a parameter set accepted by the deployment")

    # ------------------------------------------------------------------ embeddings
    def embed(self, texts: list[str], operation: str = "embed") -> tuple[list[list[float]], int]:
        if not (self.s.embedding_endpoint and self.s.embedding_api_key and self.s.embedding_deployment):
            raise LLMError("configuration", 503, "Azure OpenAI embedding deployment is not configured")
        url = (f"{self.s.embedding_endpoint}/openai/deployments/{self.s.embedding_deployment}/embeddings"
               f"?api-version={self.s.api_version}")
        vectors: list[list[float]] = []
        tokens = 0
        start = time.perf_counter()
        for i in range(0, len(texts), 16):
            try:
                data, _ = self._post(url, self.s.embedding_api_key, {"input": texts[i:i + 16]}, operation)
            except _UnsupportedParam as up:
                raise LLMError("bad_request", 502, f"Embedding request rejected parameter {up.param}")
            vectors.extend(d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"]))
            tokens += (data.get("usage") or {}).get("prompt_tokens", 0)
        log_event("embedding usage", operation=operation, deployment=self.s.embedding_deployment, inputs=len(texts),
                  prompt_tokens=tokens, total_tokens=tokens, latency_ms=int((time.perf_counter() - start) * 1000))
        return vectors, tokens


def _json(resp: httpx.Response) -> dict:
    try:
        return resp.json()
    except ValueError:
        return {}
