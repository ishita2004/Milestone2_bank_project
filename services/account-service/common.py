"""Cross-cutting plumbing used by every service.

Each service keeps its own copy of this file (copied at build time by
scripts/sync_common.py) so that every service remains an independent
codebase with no shared runtime library.

Provides:
  * correlation-ID middleware (reads/creates X-Correlation-ID, logs it, echoes it)
  * structured JSON logging
  * structured JSON error responses for every failure path
  * JWT verification helper
  * REST client helper with timeouts and clear error mapping
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import sys
import time
import uuid
from typing import Any

import httpx
import jwt
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

SERVICE_NAME = os.getenv("SERVICE_NAME", "service")
JWT_SECRET = os.getenv("JWT_SECRET", "dev-only-change-me")
INTERNAL_SERVICE_KEY = os.getenv("INTERNAL_SERVICE_KEY", "local-internal-key")
correlation_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("correlation_id", default="-")


# --------------------------------------------------------------------------- logging
class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "service": SERVICE_NAME,
            "correlation_id": correlation_id_var.get(),
            "msg": record.getMessage(),
        }
        extra = getattr(record, "fields", None)
        if extra:
            payload.update(extra)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def _configure_logging() -> logging.Logger:
    root = logging.getLogger()
    if not any(getattr(h, "_bank_json", False) for h in root.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        handler._bank_json = True  # type: ignore[attr-defined]
        root.handlers = [handler]
        root.setLevel(os.getenv("LOG_LEVEL", "INFO"))
        for noisy in ("uvicorn.access", "httpx", "httpcore", "pika", "azure"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
    return logging.getLogger(SERVICE_NAME)


log = _configure_logging()


def log_event(msg: str, level: int = logging.INFO, **fields: Any) -> None:
    log.log(level, msg, extra={"fields": fields})


# --------------------------------------------------------------------------- errors
class ApiError(Exception):
    """Raise anywhere to return a structured JSON error."""

    def __init__(self, status: int, code: str, message: str, details: Any = None, headers: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details, self.headers = status, code, message, details, headers


def error_body(status: int, code: str, message: str, details: Any = None) -> dict:
    body = {
        "error": {"code": code, "message": message, "status": status},
        "service": SERVICE_NAME,
        "correlation_id": correlation_id_var.get(),
    }
    if details is not None:
        body["error"]["details"] = details
    return body


_STATUS_CODES = {400: "BAD_REQUEST", 401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED",
                 409: "CONFLICT", 413: "PAYLOAD_TOO_LARGE", 422: "UNPROCESSABLE", 429: "RATE_LIMITED",
                 500: "INTERNAL_ERROR", 502: "BAD_GATEWAY", 503: "SERVICE_UNAVAILABLE", 504: "GATEWAY_TIMEOUT"}


def setup_service(app: FastAPI) -> None:
    @app.middleware("http")
    async def correlation_middleware(request: Request, call_next):
        cid = request.headers.get("x-correlation-id") or str(uuid.uuid4())
        token = correlation_id_var.set(cid)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:  # pragma: no cover - last-resort guard
            log.exception("unhandled error")
            response = JSONResponse(error_body(500, "INTERNAL_ERROR", "Unexpected server error"), status_code=500)
        response.headers["X-Correlation-ID"] = cid
        if request.url.path != "/health":
            log_event("request", method=request.method, path=request.url.path, status=response.status_code,
                      duration_ms=round((time.perf_counter() - start) * 1000, 1))
        correlation_id_var.reset(token)
        return response

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return JSONResponse(error_body(exc.status, exc.code, exc.message, exc.details), status_code=exc.status, headers=exc.headers)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException):
        message = exc.detail if isinstance(exc.detail, str) else "Request failed"
        return JSONResponse(error_body(exc.status_code, _STATUS_CODES.get(exc.status_code, "ERROR"), message),
                            status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError):
        # Strip the echoed "input" so user-supplied PII is never reflected back or logged.
        details = [{"field": ".".join(str(p) for p in e.get("loc", [])), "message": e.get("msg")} for e in exc.errors()]
        return JSONResponse(error_body(422, "VALIDATION_ERROR", "Request body or parameters are invalid", details), status_code=422)


# --------------------------------------------------------------------------- auth
def decode_token(authorization: str | None) -> dict:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise ApiError(401, "UNAUTHORIZED", "Missing bearer token")
    try:
        return jwt.decode(authorization[7:].strip(), JWT_SECRET, algorithms=["HS256"], options={"require": ["sub", "exp"]})
    except jwt.ExpiredSignatureError:
        raise ApiError(401, "TOKEN_EXPIRED", "Token has expired")
    except jwt.PyJWTError:
        raise ApiError(401, "UNAUTHORIZED", "Invalid token")


def require_admin(claims: dict) -> None:
    if claims.get("role") != "ADMIN":
        raise ApiError(403, "FORBIDDEN", "ADMIN role required")


def require_internal(key: str | None) -> None:
    if key != INTERNAL_SERVICE_KEY:
        raise ApiError(403, "FORBIDDEN", "Invalid internal service key")


# --------------------------------------------------------------------------- REST client
def call_service(method: str, url: str, *, timeout: float = 5.0, headers: dict | None = None, **kwargs) -> httpx.Response:
    """Synchronous REST call to another service, with timeout and correlation-ID propagation.

    Downstream structured errors are re-raised with the same status; transport errors map to 503/504.
    """
    hdrs = {"X-Correlation-ID": correlation_id_var.get()}
    hdrs.update(headers or {})
    target = url.split("/")[2] if "//" in url else url
    try:
        resp = httpx.request(method, url, headers=hdrs, timeout=timeout, **kwargs)
    except httpx.TimeoutException:
        log_event("downstream timeout", level=logging.WARNING, target=target)
        raise ApiError(504, "UPSTREAM_TIMEOUT", f"{target} did not respond within {timeout}s")
    except httpx.RequestError as exc:
        log_event("downstream unavailable", level=logging.WARNING, target=target, error=str(exc))
        raise ApiError(503, "UPSTREAM_UNAVAILABLE", f"{target} is unavailable")
    if resp.status_code >= 400:
        try:
            err = resp.json().get("error", {})
            raise ApiError(resp.status_code, err.get("code", "UPSTREAM_ERROR"), err.get("message", "Upstream error"), err.get("details"))
        except ValueError:
            raise ApiError(502, "UPSTREAM_ERROR", f"{target} returned HTTP {resp.status_code}")
    return resp
