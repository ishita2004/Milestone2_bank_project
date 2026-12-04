"""api-gateway: single entry point - routing, token validation (via auth-service), rate limiting, correlation IDs.

Owns: no data store (rate-limit counters are in memory).
"""
import asyncio
import os
import re
import time
from collections import defaultdict, deque

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from common import ApiError, correlation_id_var, error_body, log_event, setup_service

SERVICES = {
    "auth": os.getenv("AUTH_SERVICE_URL", "http://auth-service:8000"),
    "customer": os.getenv("CUSTOMER_SERVICE_URL", "http://customer-service:8000"),
    "account": os.getenv("ACCOUNT_SERVICE_URL", "http://account-service:8000"),
    "transaction": os.getenv("TRANSACTION_SERVICE_URL", "http://transaction-service:8000"),
    "notification": os.getenv("NOTIFICATION_SERVICE_URL", "http://notification-service:8000"),
    "document": os.getenv("DOCUMENT_SERVICE_URL", "http://document-service:8000"),
    "ai": os.getenv("AI_SERVICE_URL", "http://ai-assistant-service:8000"),
}
# First match wins; statement lives in transaction-service even though it is under /accounts.
ROUTES = [
    (re.compile(r"^/auth(/|$)"), "auth"),
    (re.compile(r"^/customers(/|$)"), "customer"),
    (re.compile(r"^/accounts/[^/]+/statement$"), "transaction"),
    (re.compile(r"^/accounts(/|$)"), "account"),
    (re.compile(r"^/transactions(/|$)"), "transaction"),
    (re.compile(r"^/notifications(/|$)"), "notification"),
    (re.compile(r"^/documents(/|$)"), "document"),
    (re.compile(r"^/ai(/|$)"), "ai"),
]
PUBLIC = {("POST", "/auth/register"), ("POST", "/auth/login")}
RATE_LIMIT = int(os.getenv("GATEWAY_RATE_LIMIT_PER_MINUTE", "120"))
HOP = {"host", "content-length", "connection", "keep-alive", "transfer-encoding", "upgrade", "accept-encoding"}
PASS_BACK = {"content-type", "content-disposition", "retry-after", "x-ratelimit-remaining"}

app = FastAPI(title="API Gateway", version="1.0.0")
setup_service(app)
_hits: dict[str, deque] = defaultdict(deque)
client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=3.0))


def rate_limited(key: str) -> int | None:
    now = time.monotonic()
    q = _hits[key]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        return int(60 - (now - q[0])) + 1
    q.append(now)
    return None


UI_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "index.html")


@app.get("/", include_in_schema=False)
async def web_ui():
    """Browser UI (static page that calls this gateway's API with the user's JWT)."""
    return FileResponse(UI_FILE, media_type="text/html")


@app.get("/health")
async def health():
    return {"status": "ok", "service": "api-gateway"}


@app.get("/health/services")
async def health_all():
    async def probe(name, url):
        try:
            r = await client.get(f"{url}/health", timeout=3)
            return name, r.json() if r.status_code == 200 else {"status": "down", "http": r.status_code}
        except Exception as exc:
            return name, {"status": "down", "error": type(exc).__name__}
    results = dict(await asyncio.gather(*(probe(n, u) for n, u in SERVICES.items())))
    overall = "ok" if all(v.get("status") == "ok" for v in results.values()) else "degraded"
    return JSONResponse({"status": overall, "services": results}, status_code=200 if overall == "ok" else 503)


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(path: str, request: Request):
    full = "/" + path
    if full.startswith("/internal") or "/internal/" in full:
        raise ApiError(404, "NOT_FOUND", "Unknown route")
    upstream = next((SERVICES[svc] for rx, svc in ROUTES if rx.match(full)), None)
    if not upstream:
        raise ApiError(404, "NOT_FOUND", f"No route for {full}")

    cid = correlation_id_var.get()
    auth = request.headers.get("authorization")
    identity = {"user_id": None, "role": None}
    if (request.method, full) not in PUBLIC:
        if not auth:
            raise ApiError(401, "UNAUTHORIZED", "Missing bearer token")
        try:
            v = await client.get(f"{SERVICES['auth']}/auth/validate", headers={"Authorization": auth, "X-Correlation-ID": cid}, timeout=3)
        except httpx.RequestError:
            raise ApiError(503, "AUTH_UNAVAILABLE", "Auth service unavailable")
        if v.status_code != 200:
            err = v.json().get("error", {}) if v.headers.get("content-type", "").startswith("application/json") else {}
            raise ApiError(401, err.get("code", "UNAUTHORIZED"), err.get("message", "Invalid token"))
        identity = {"user_id": v.json()["user_id"], "role": v.json()["role"]}

    key = identity["user_id"] or (request.client.host if request.client else "anon")
    retry = rate_limited(key)
    if retry:
        log_event("gateway rate limit", key=key[:8])
        return JSONResponse(error_body(429, "RATE_LIMITED", f"Too many requests; limit is {RATE_LIMIT}/minute"),
                            status_code=429, headers={"Retry-After": str(retry), "X-Correlation-ID": cid})

    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
    headers["X-Correlation-ID"] = cid
    if identity["user_id"]:
        headers["X-User-Id"], headers["X-User-Role"] = identity["user_id"], identity["role"]
    try:
        r = await client.request(request.method, upstream + full, content=await request.body(), headers=headers,
                                 params=request.query_params)
    except httpx.TimeoutException:
        raise ApiError(504, "UPSTREAM_TIMEOUT", "Downstream service timed out")
    except httpx.RequestError:
        raise ApiError(503, "UPSTREAM_UNAVAILABLE", "Downstream service unavailable")
    log_event("routed", path=full, upstream=upstream.split("//")[1], status=r.status_code, user_id=identity["user_id"])
    out = {k: v for k, v in r.headers.items() if k.lower() in PASS_BACK}
    return Response(r.content, status_code=r.status_code, headers=out)
