"""account-service: open account, view balance, list accounts.

Owns: accounts database (SQLite volume account_data). It is the only service that changes balances.
Balance changes arrive through POST /internal/operations, which is
  * atomic   - a transfer debits and credits inside one SQLite IMMEDIATE transaction
  * idempotent - each operation carries an op_id; a replayed op_id returns the stored result
"""
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Literal

from fastapi import FastAPI, Header
from pydantic import BaseModel, Field

from common import ApiError, call_service, decode_token, log_event, require_internal, setup_service, INTERNAL_SERVICE_KEY

DB = os.getenv("ACCOUNT_DB", "/data/account.db")
CUSTOMER_URL = os.getenv("CUSTOMER_SERVICE_URL", "http://customer-service:8000")
app = FastAPI(title="Account Service", version="1.0.0")
setup_service(app)


def db() -> sqlite3.Connection:
    c = sqlite3.connect(DB, timeout=10, isolation_level=None)  # autocommit; explicit BEGIN for multi-statement work
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    c = db()
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("""CREATE TABLE IF NOT EXISTS accounts(
        account_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, type TEXT NOT NULL CHECK(type IN ('SAVINGS','CURRENT')),
        currency TEXT NOT NULL DEFAULT 'INR', balance_cents INTEGER NOT NULL DEFAULT 0 CHECK(balance_cents >= 0),
        status TEXT NOT NULL DEFAULT 'ACTIVE', created_at TEXT NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts(user_id)")
    c.execute("""CREATE TABLE IF NOT EXISTS operations(
        op_id TEXT PRIMARY KEY, kind TEXT NOT NULL, request TEXT NOT NULL, result TEXT NOT NULL, created_at TEXT NOT NULL)""")
    c.close()


init()


def view(row: sqlite3.Row) -> dict:
    return {"account_id": row["account_id"], "account_number": row["account_id"], "type": row["type"],
            "currency": row["currency"], "balance": row["balance_cents"] / 100, "balance_cents": row["balance_cents"],
            "status": row["status"], "created_at": row["created_at"]}


class OpenAccountBody(BaseModel):
    type: Literal["SAVINGS", "CURRENT", "savings", "current"] = "SAVINGS"


class OperationBody(BaseModel):
    op_id: str = Field(min_length=8, max_length=100)
    kind: Literal["DEPOSIT", "WITHDRAW", "TRANSFER"]
    amount_cents: int = Field(gt=0, le=10_000_000_00)
    account_id: str | None = None          # DEPOSIT / WITHDRAW
    from_account: str | None = None        # TRANSFER
    to_account: str | None = None          # TRANSFER


@app.get("/health")
def health():
    c = db(); c.execute("SELECT 1"); c.close()
    return {"status": "ok", "service": "account-service", "database": "ok"}


@app.post("/accounts", status_code=201)
def open_account(body: OpenAccountBody, authorization: str | None = Header(None)):
    claims = decode_token(authorization)
    # Synchronous REST call (with timeout) to customer-service: a profile must exist first.
    call_service("GET", f"{CUSTOMER_URL}/internal/customers/{claims['sub']}", headers={"X-Internal-Key": INTERNAL_SERVICE_KEY})
    c = db()
    for _ in range(5):
        number = "50" + "".join(secrets.choice("0123456789") for _ in range(9))  # 11 digits: never collides with card/Aadhaar/phone masks
        try:
            c.execute("INSERT INTO accounts(account_id,user_id,type,balance_cents,created_at) VALUES(?,?,?,?,?)",
                      (number, claims["sub"], body.type.upper(), 0, datetime.now(timezone.utc).isoformat()))
            break
        except sqlite3.IntegrityError:
            continue
    row = c.execute("SELECT * FROM accounts WHERE account_id=?", (number,)).fetchone()
    c.close()
    log_event("account opened", user_id=claims["sub"], account_id=number, type=body.type.upper())
    return view(row)


@app.get("/accounts")
def list_accounts(authorization: str | None = Header(None)):
    claims = decode_token(authorization)
    c = db()
    rows = c.execute("SELECT * FROM accounts WHERE user_id=? ORDER BY created_at", (claims["sub"],)).fetchall()
    c.close()
    return [view(r) for r in rows]


@app.get("/accounts/{account_id}")
def get_account(account_id: str, authorization: str | None = Header(None)):
    claims = decode_token(authorization)
    c = db()
    row = c.execute("SELECT * FROM accounts WHERE account_id=?", (account_id,)).fetchone()
    c.close()
    if not row:
        raise ApiError(404, "ACCOUNT_NOT_FOUND", "Account not found")
    if row["user_id"] != claims["sub"] and claims.get("role") != "ADMIN":
        log_event("forbidden account access", user_id=claims["sub"], account_id=account_id)
        raise ApiError(403, "FORBIDDEN", "You can only access your own accounts")
    return view(row)


# ------------------------------------------------------------------ internal (service-to-service only)
@app.get("/internal/accounts/{account_id}")
def internal_get(account_id: str, x_internal_key: str | None = Header(None)):
    require_internal(x_internal_key)
    c = db()
    row = c.execute("SELECT * FROM accounts WHERE account_id=?", (account_id,)).fetchone()
    c.close()
    if not row:
        raise ApiError(404, "ACCOUNT_NOT_FOUND", f"Account {account_id} not found")
    return view(row) | {"user_id": row["user_id"]}


@app.post("/internal/operations")
def apply_operation(body: OperationBody, x_internal_key: str | None = Header(None)):
    require_internal(x_internal_key)
    c = db()
    try:
        c.execute("BEGIN IMMEDIATE")  # serialises writers: no lost updates, no partial transfer
        prior = c.execute("SELECT * FROM operations WHERE op_id=?", (body.op_id,)).fetchone()
        if prior:
            c.execute("ROLLBACK")
            if json.loads(prior["request"]) != body.model_dump():
                raise ApiError(409, "OPERATION_ID_REUSED", "This request ID was already used with different parameters")
            log_event("operation replayed (idempotent)", op_id=body.op_id)
            return json.loads(prior["result"]) | {"replayed": True}

        def load(acc_id: str | None) -> sqlite3.Row:
            row = c.execute("SELECT * FROM accounts WHERE account_id=?", (acc_id,)).fetchone()
            if not row:
                raise ApiError(404, "ACCOUNT_NOT_FOUND", f"Account {acc_id} not found")
            if row["status"] != "ACTIVE":
                raise ApiError(422, "ACCOUNT_INACTIVE", f"Account {acc_id} is not active")
            return row

        def insufficient(row: sqlite3.Row):
            raise ApiError(422, "INSUFFICIENT_FUNDS",
                           f"Insufficient funds: available balance is {row['balance_cents'] / 100:.2f}, "
                           f"requested {body.amount_cents / 100:.2f}")

        if body.kind == "DEPOSIT":
            acc = load(body.account_id)
            c.execute("UPDATE accounts SET balance_cents=balance_cents+? WHERE account_id=?", (body.amount_cents, acc["account_id"]))
            result = {"account_id": acc["account_id"], "balance_cents": acc["balance_cents"] + body.amount_cents}
        elif body.kind == "WITHDRAW":
            acc = load(body.account_id)
            if acc["balance_cents"] < body.amount_cents:
                insufficient(acc)
            c.execute("UPDATE accounts SET balance_cents=balance_cents-? WHERE account_id=?", (body.amount_cents, acc["account_id"]))
            result = {"account_id": acc["account_id"], "balance_cents": acc["balance_cents"] - body.amount_cents}
        else:
            if body.from_account == body.to_account:
                raise ApiError(400, "SAME_ACCOUNT", "Source and destination accounts must differ")
            src, dst = load(body.from_account), load(body.to_account)
            if src["balance_cents"] < body.amount_cents:
                insufficient(src)
            c.execute("UPDATE accounts SET balance_cents=balance_cents-? WHERE account_id=?", (body.amount_cents, src["account_id"]))
            c.execute("UPDATE accounts SET balance_cents=balance_cents+? WHERE account_id=?", (body.amount_cents, dst["account_id"]))
            result = {"from_account": src["account_id"], "to_account": dst["account_id"],
                      "from_balance_cents": src["balance_cents"] - body.amount_cents,
                      "to_balance_cents": dst["balance_cents"] + body.amount_cents, "to_owner": dst["user_id"]}
        c.execute("INSERT INTO operations VALUES(?,?,?,?,?)", (body.op_id, body.kind, json.dumps(body.model_dump()),
                                                               json.dumps(result), datetime.now(timezone.utc).isoformat()))
        c.execute("COMMIT")
        log_event("operation applied", op_id=body.op_id, kind=body.kind, amount_cents=body.amount_cents)
        return result | {"replayed": False}
    except Exception:
        if c.in_transaction:
            c.execute("ROLLBACK")
        raise
    finally:
        c.close()
