"""Error handling for Azure OpenAI calls: 429 back-off, timeouts, content filter, unsupported parameters."""
import json
from dataclasses import replace

import httpx
import pytest

from llm import AzureOpenAIClient, ContentFilteredError, LLMError
from settings import Settings

S = replace(Settings(), endpoint="https://example.openai.azure.com", api_key="test", chat_deployment="gpt-5-nano",
            embedding_deployment="text-embedding-3-small", embedding_endpoint="https://example.openai.azure.com",
            embedding_api_key="test", max_retries=3)
OK = {"choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
      "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60,
                "completion_tokens_details": {"reasoning_tokens": 4}}}


def client(handler):
    sleeps = []
    return AzureOpenAIClient(S, transport=httpx.MockTransport(handler), sleep=sleeps.append), sleeps


def chat(c, **kw):
    return c.chat([{"role": "user", "content": "hi"}], operation="test", max_output_tokens=100, temperature=0.2, **kw)


def test_429_retries_with_retry_after_then_succeeds():
    calls = []

    def handler(req):
        calls.append(req)
        if len(calls) < 3:
            return httpx.Response(429, headers={"retry-after": "2"}, json={"error": {"code": "429", "message": "rate"}})
        return httpx.Response(200, json=OK)

    c, sleeps = client(handler)
    res = chat(c)
    assert res.content == '{"ok": true}' and res.attempts == 3
    assert sleeps == [2.0, 2.0]
    assert res.usage == {"prompt_tokens": 50, "completion_tokens": 10, "reasoning_tokens": 4, "total_tokens": 60}


def test_429_exhausted_raises_rate_limited():
    c, sleeps = client(lambda r: httpx.Response(429, json={"error": {"message": "rate"}}))
    with pytest.raises(LLMError) as e:
        chat(c)
    assert e.value.kind == "rate_limited" and e.value.status == 429
    assert len(sleeps) == 3            # exponential back-off between 4 attempts
    assert sleeps[0] < sleeps[1] < sleeps[2]


def test_timeout_retries_then_fails_with_504():
    def handler(req):
        raise httpx.ReadTimeout("slow", request=req)

    c, sleeps = client(handler)
    with pytest.raises(LLMError) as e:
        chat(c)
    assert e.value.kind == "timeout" and e.value.status == 504 and len(sleeps) == 3


def test_server_error_then_success():
    n = []

    def handler(req):
        n.append(1)
        return httpx.Response(503, json={}) if len(n) == 1 else httpx.Response(200, json=OK)

    c, _ = client(handler)
    assert chat(c).attempts == 2


def test_prompt_content_filter():
    body = {"error": {"code": "content_filter", "message": "filtered",
                      "innererror": {"code": "ResponsibleAIPolicyViolation", "content_filter_result": {"violence": {"filtered": True}}}}}
    c, sleeps = client(lambda r: httpx.Response(400, json=body))
    with pytest.raises(ContentFilteredError) as e:
        chat(c)
    assert e.value.stage == "prompt" and sleeps == []   # never retried


def test_completion_content_filter():
    body = {"choices": [{"message": {"content": ""}, "finish_reason": "content_filter"}], "usage": {}}
    c, _ = client(lambda r: httpx.Response(200, json=body))
    with pytest.raises(ContentFilteredError) as e:
        chat(c)
    assert e.value.stage == "completion"


def test_unsupported_temperature_is_dropped_and_remembered():
    seen = []

    def handler(req):
        payload = json.loads(req.content)
        seen.append(payload)
        if "temperature" in payload:
            return httpx.Response(400, json={"error": {"code": "unsupported_value", "param": "temperature",
                                                       "message": "Unsupported value: 'temperature' does not support 0.2"}})
        return httpx.Response(200, json=OK)

    c, _ = client(handler)
    res = chat(c)
    assert res.dropped_params == ["temperature"] and "temperature" not in res.effective_params
    assert "temperature" in c.unsupported
    chat(c)                                              # second call does not even try
    assert "temperature" not in seen[-1]


def test_strict_params_reports_unsupported():
    c, _ = client(lambda r: httpx.Response(400, json={"error": {"code": "unsupported_value", "param": "temperature",
                                                                "message": "unsupported"}}))
    with pytest.raises(LLMError) as e:
        chat(c, strict_params=True)
    assert e.value.kind == "unsupported_parameter"


def test_reasoning_budget_exhausted_retries_with_bigger_budget():
    budgets = []

    def handler(req):
        p = json.loads(req.content)
        budgets.append(p["max_completion_tokens"])
        if len(budgets) == 1:
            return httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": "length"}],
                                             "usage": {"completion_tokens": 100, "completion_tokens_details": {"reasoning_tokens": 100}}})
        return httpx.Response(200, json=OK)

    c, _ = client(handler)
    assert chat(c).content and budgets == [100, 200]


def test_auth_error_not_retried():
    c, sleeps = client(lambda r: httpx.Response(401, json={"error": {"code": "401", "message": "bad key"}}))
    with pytest.raises(LLMError) as e:
        chat(c)
    assert e.value.kind == "configuration" and sleeps == []


def test_embeddings_batch_and_usage():
    def handler(req):
        inputs = json.loads(req.content)["input"]
        return httpx.Response(200, json={"data": [{"index": i, "embedding": [0.1, 0.2]} for i in range(len(inputs))],
                                         "usage": {"prompt_tokens": 5 * len(inputs)}})

    c, _ = client(handler)
    vecs, tokens = c.embed([f"t{i}" for i in range(20)])
    assert len(vecs) == 20 and tokens == 100
