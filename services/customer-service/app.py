"""customer-service: customer profile and KYC status.

Owns: customers database (SQLite volume customer_data).
"""
import os
import sqlite3
from datetime import date, datetime, timezone
from typing import Literal

from fastapi import FastAPI, Header
from pydantic import BaseModel, Field

from common import ApiError, decode_token, log_event, require_admin, require_internal, setup_service

DB = os.getenv("CUSTOMER_DB", "/data/customer.db")
app = FastAPI(title="Customer Service", version="1.0.0")
setup_service(app)


def db() -> sqlite3.Connection:
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    c = db()
    c.execute("""CREATE TABLE IF NOT EXISTS customers(
        user_id TEXT PRIMARY KEY, full_name TEXT NOT NULL, date_of_birth TEXT, phone TEXT, address TEXT,
        kyc_status TEXT NOT NULL DEFAULT 'PENDING', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    c.commit()
    c.close()


init()


class ProfileBody(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    date_of_birth: date | None = None
    phone: str | None = Field(default=None, max_length=20)
    address: str | None = Field(default=None, max_length=300)


class KycBody(BaseModel):
    kyc_status: Literal["PENDING", "VERIFIED", "REJECTED"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@app.get("/health")
def health():
    c = db(); c.execute("SELECT 1"); c.close()
    return {"status": "ok", "service": "customer-service", "database": "ok"}


@app.post("/customers", status_code=201)
def create_profile(body: ProfileBody, authorization: str | None = Header(None)):
    claims = decode_token(authorization)
    c = db()
    if c.execute("SELECT 1 FROM customers WHERE user_id=?", (claims["sub"],)).fetchone():
        c.close()
        raise ApiError(409, "PROFILE_EXISTS", "Profile already exists; use PUT /customers/me to update it")
    # Demo simplification: KYC is auto-verified when a complete profile is supplied.
    kyc = "VERIFIED" if body.date_of_birth and body.address else "PENDING"
    c.execute("INSERT INTO customers VALUES(?,?,?,?,?,?,?,?)",
              (claims["sub"], body.full_name, body.date_of_birth.isoformat() if body.date_of_birth else None,
               body.phone, body.address, kyc, _now(), _now()))
    c.commit()
    row = c.execute("SELECT * FROM customers WHERE user_id=?", (claims["sub"],)).fetchone()
    c.close()
    log_event("customer profile created", user_id=claims["sub"], kyc_status=kyc)
    return dict(row)


@app.get("/customers/me")
def get_me(authorization: str | None = Header(None)):
    claims = decode_token(authorization)
    c = db()
    row = c.execute("SELECT * FROM customers WHERE user_id=?", (claims["sub"],)).fetchone()
    c.close()
    if not row:
        raise ApiError(404, "PROFILE_NOT_FOUND", "Customer profile not found; create it with POST /customers")
    return dict(row)


@app.put("/customers/me")
def update_me(body: ProfileBody, authorization: str | None = Header(None)):
    claims = decode_token(authorization)
    c = db()
    cur = c.execute("UPDATE customers SET full_name=?, date_of_birth=?, phone=?, address=?, updated_at=? WHERE user_id=?",
                    (body.full_name, body.date_of_birth.isoformat() if body.date_of_birth else None, body.phone,
                     body.address, _now(), claims["sub"]))
    c.commit()
    if cur.rowcount == 0:
        c.close()
        raise ApiError(404, "PROFILE_NOT_FOUND", "Customer profile not found")
    row = c.execute("SELECT * FROM customers WHERE user_id=?", (claims["sub"],)).fetchone()
    c.close()
    return dict(row)


@app.patch("/customers/{user_id}/kyc")
def set_kyc(user_id: str, body: KycBody, authorization: str | None = Header(None)):
    require_admin(decode_token(authorization))
    c = db()
    cur = c.execute("UPDATE customers SET kyc_status=?, updated_at=? WHERE user_id=?", (body.kyc_status, _now(), user_id))
    c.commit(); c.close()
    if cur.rowcount == 0:
        raise ApiError(404, "PROFILE_NOT_FOUND", "Customer profile not found")
    log_event("kyc status changed", user_id=user_id, kyc_status=body.kyc_status)
    return {"user_id": user_id, "kyc_status": body.kyc_status}


@app.get("/internal/customers/{user_id}")
def internal_get(user_id: str, x_internal_key: str | None = Header(None)):
    """Service-to-service lookup (account-service checks a profile exists before opening an account)."""
    require_internal(x_internal_key)
    c = db()
    row = c.execute("SELECT user_id, full_name, kyc_status FROM customers WHERE user_id=?", (user_id,)).fetchone()
    c.close()
    if not row:
        raise ApiError(404, "PROFILE_NOT_FOUND", "Customer profile not found; create it with POST /customers first")
    return dict(row)
