"""Tiny standard-library client for the gateway, shared by smoke_test.py, demo.py and eval/run_experiments.py."""
from __future__ import annotations

import json
import mimetypes
import os
import time
import urllib.error
import urllib.request
import uuid

BASE = os.getenv("BANK_API", "http://localhost:8080")


def load_env(path: str | None = None) -> dict:
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".env")
    env = {}
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


class Resp:
    def __init__(self, status, body, headers):
        self.status, self.body, self.headers = status, body, headers

    def __getitem__(self, k):
        return self.body[k]

    def get(self, k, d=None):
        return self.body.get(k, d) if isinstance(self.body, dict) else d


def call(method: str, path: str, body=None, token: str | None = None, file_path: str | None = None,
         cid: str | None = None, timeout: float = 120) -> Resp:
    headers = {"X-Correlation-ID": cid or f"cli-{uuid.uuid4().hex[:12]}"}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if file_path:
        boundary = uuid.uuid4().hex
        name = os.path.basename(file_path)
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        with open(file_path, "rb") as fh:
            content = fh.read()
        data = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
                f"Content-Type: {ctype}\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw, status, hdrs = r.read(), r.status, dict(r.headers)
    except urllib.error.HTTPError as e:
        raw, status, hdrs = e.read(), e.code, dict(e.headers)
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = raw.decode(errors="replace")
    return Resp(status, parsed, hdrs)


def wait_healthy(timeout: int = 240) -> dict:
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = call("GET", "/health/services", timeout=10)
            if last.status == 200:
                return last.body
        except Exception:
            pass
        time.sleep(3)
    raise SystemExit(f"Services not healthy after {timeout}s: {last.body if last else 'gateway unreachable'}")


def login(email: str, password: str) -> str:
    r = call("POST", "/auth/login", {"email": email, "password": password})
    if r.status != 200:
        raise SystemExit(f"login failed for {email}: {r.status} {r.body}")
    return r["access_token"]


def register_and_login(email: str, password: str = "Passw0rd!demo") -> str:
    call("POST", "/auth/register", {"email": email, "password": password})
    return login(email, password)


def admin_token() -> str:
    env = load_env()
    return login(os.getenv("ADMIN_EMAIL", env.get("ADMIN_EMAIL", "admin@nimbusbank.local")),
                 os.getenv("ADMIN_PASSWORD", env.get("ADMIN_PASSWORD", "")))
