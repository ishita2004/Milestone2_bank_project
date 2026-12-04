"""auth-service: registration, login, JWT issue/validation, roles (CUSTOMER, ADMIN).

Owns: users database (SQLite volume auth_data).
Publishes: user.login events to RabbitMQ (best effort, never blocks login).
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pika
from fastapi import FastAPI, Header
from pydantic import BaseModel, EmailStr, Field

from common import ApiError, JWT_SECRET, correlation_id_var, decode_token, log_event, setup_service

DB = os.getenv("AUTH_DB", "/data/auth.db")
TOKEN_TTL_MIN = int(os.getenv("JWT_TTL_MINUTES", "120"))
RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/%2F")
EXCHANGE = "bank.events"

app = FastAPI(title="Auth Service", version="1.0.0")
setup_service(app)


def db() -> sqlite3.Connection:
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)
    return "pbkdf2_sha256$200000$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt, digest = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt), int(iterations))
        return hmac.compare_digest(calc, base64.b64decode(digest))
    except Exception:
        return False


def init() -> None:
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    c = db()
    c.execute("""CREATE TABLE IF NOT EXISTS users(
        id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('CUSTOMER','ADMIN')), created_at TEXT NOT NULL)""")
    # ADMIN accounts cannot be self-registered; one is seeded from environment variables.
    admin_email, admin_pw = os.getenv("ADMIN_EMAIL"), os.getenv("ADMIN_PASSWORD")
    if admin_email and admin_pw and not c.execute("SELECT 1 FROM users WHERE email=?", (admin_email.lower(),)).fetchone():
        c.execute("INSERT INTO users VALUES(?,?,?,?,?)", (str(uuid.uuid4()), admin_email.lower(), hash_password(admin_pw),
                                                          "ADMIN", datetime.now(timezone.utc).isoformat()))
        log_event("seeded admin user", email_domain=admin_email.split("@")[-1])
    c.commit()
    c.close()


init()


def publish_async(routing_key: str, event: dict) -> None:
    """Fire-and-forget event publish; login must never wait on (or fail because of) the broker."""
    cid = correlation_id_var.get()

    def _send():
        try:
            conn = pika.BlockingConnection(pika.URLParameters(RABBITMQ_URL))
            ch = conn.channel()
            ch.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
            ch.basic_publish(EXCHANGE, routing_key, json.dumps(event),
                             pika.BasicProperties(delivery_mode=2, content_type="application/json",
                                                  correlation_id=cid, message_id=event["event_id"]))
            conn.close()
        except Exception as exc:  # broker down: login still succeeds, the event is dropped and logged
            log_event("event publish failed", routing_key=routing_key, error=str(exc), correlation_id=cid)

    threading.Thread(target=_send, daemon=True).start()


class RegisterBody(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginBody(BaseModel):
    email: str = Field(min_length=3, max_length=254)   # no format validation on login (seeded admin uses a .local domain)
    password: str = Field(min_length=1, max_length=128)


@app.get("/health")
def health():
    try:
        c = db(); c.execute("SELECT 1"); c.close()
        return {"status": "ok", "service": "auth-service", "database": "ok"}
    except Exception as exc:
        raise ApiError(503, "UNHEALTHY", f"database error: {exc}")


@app.post("/auth/register", status_code=201)
def register(body: RegisterBody):
    uid = str(uuid.uuid4())
    c = db()
    try:
        c.execute("INSERT INTO users VALUES(?,?,?,?,?)", (uid, body.email.lower(), hash_password(body.password), "CUSTOMER",
                                                          datetime.now(timezone.utc).isoformat()))
        c.commit()
    except sqlite3.IntegrityError:
        raise ApiError(409, "EMAIL_EXISTS", "Email already registered")
    finally:
        c.close()
    log_event("user registered", user_id=uid)
    return {"id": uid, "email": body.email.lower(), "role": "CUSTOMER"}


@app.post("/auth/login")
def login(body: LoginBody):
    c = db()
    row = c.execute("SELECT * FROM users WHERE email=?", (body.email.lower(),)).fetchone()
    c.close()
    if not row or not verify_password(body.password, row["password_hash"]):
        log_event("login failed")
        raise ApiError(401, "INVALID_CREDENTIALS", "Invalid email or password")
    now = datetime.now(timezone.utc)
    claims = {"sub": row["id"], "email": row["email"], "role": row["role"], "iss": "bank-auth-service",
              "iat": now, "exp": now + timedelta(minutes=TOKEN_TTL_MIN), "jti": str(uuid.uuid4())}
    token = jwt.encode(claims, JWT_SECRET, algorithm="HS256")
    publish_async("user.login", {"event_id": str(uuid.uuid4()), "type": "user.login", "user_id": row["id"],
                                 "occurred_at": now.isoformat(), "correlation_id": correlation_id_var.get()})
    log_event("login succeeded", user_id=row["id"], role=row["role"])
    return {"access_token": token, "token_type": "Bearer", "expires_in": TOKEN_TTL_MIN * 60,
            "role": row["role"], "user_id": row["id"]}


@app.get("/auth/validate")
def validate(authorization: str | None = Header(None)):
    claims = decode_token(authorization)
    return {"valid": True, "user_id": claims["sub"], "role": claims.get("role"), "email": claims.get("email")}


@app.get("/auth/me")
def me(authorization: str | None = Header(None)):
    claims = decode_token(authorization)
    return {"user_id": claims["sub"], "email": claims.get("email"), "role": claims.get("role")}
