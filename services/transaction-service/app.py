"""transaction-service: deposit, withdraw, transfer, statement.

Owns: transactions database (SQLite volume transaction_data): transfers, ledger, outbox.

Idempotent transfers (B4):
  1. requestId is the primary key of `transfers`; a repeat returns the stored result.
  2. The balance change is sent to account-service with op_id = "transfer:<requestId>", which account-service
     de-duplicates too - so a crash between steps can never cause a double debit.
Event delivery (B6): the transfer row, its ledger lines and an `outbox` row are written in ONE local
transaction. A background relay publishes outbox rows to RabbitMQ and marks them sent, so the transfer API never
waits for notification-service, and an event is not lost if RabbitMQ is briefly down.
"""
import json
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pika
from fastapi import FastAPI, Header, Query
from pydantic import BaseModel, Field, field_validator

from common import (INTERNAL_SERVICE_KEY, ApiError, call_service, correlation_id_var, decode_token, log_event,
                    setup_service)

DB = os.getenv("TRANSACTION_DB", "/data/transaction.db")
ACCOUNT_URL = os.getenv("ACCOUNT_SERVICE_URL", "http://account-service:8000")
RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/%2F")
EXCHANGE = "bank.events"
INTERNAL = {"X-Internal-Key": INTERNAL_SERVICE_KEY}

app = FastAPI(title="Transaction Service", version="1.0.0")
setup_service(app)


def db() -> sqlite3.Connection:
    c = sqlite3.connect(DB, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    c = db()
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("""CREATE TABLE IF NOT EXISTS transfers(
        request_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, from_account TEXT NOT NULL, to_account TEXT NOT NULL,
        amount_cents INTEGER NOT NULL, status TEXT NOT NULL, result TEXT, correlation_id TEXT, created_at TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS ledger(
        id TEXT PRIMARY KEY, account_id TEXT NOT NULL, type TEXT NOT NULL, amount_cents INTEGER NOT NULL,
        balance_after_cents INTEGER NOT NULL, counterparty_account TEXT, reference TEXT, description TEXT,
        initiated_by TEXT, correlation_id TEXT, created_at TEXT NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_ledger_account ON ledger(account_id, created_at)")
    c.execute("""CREATE TABLE IF NOT EXISTS outbox(
        id TEXT PRIMARY KEY, routing_key TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL,
        published_at TEXT, attempts INTEGER NOT NULL DEFAULT 0)""")
    c.close()


init()


# ------------------------------------------------------------------ outbox relay
_relay_wakeup = threading.Event()
_relay_state = {"connected": False, "last_error": None}


def outbox_relay() -> None:
    conn = None
    while True:
        _relay_wakeup.wait(timeout=3)
        _relay_wakeup.clear()
        try:
            c = db()
            rows = c.execute("SELECT * FROM outbox WHERE published_at IS NULL ORDER BY created_at LIMIT 50").fetchall()
            if rows:
                if conn is None or conn.is_closed:
                    conn = pika.BlockingConnection(pika.URLParameters(RABBITMQ_URL))
                ch = conn.channel()
                ch.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
                ch.confirm_delivery()
                for r in rows:
                    payload = json.loads(r["payload"])
                    ch.basic_publish(EXCHANGE, r["routing_key"], r["payload"],
                                     pika.BasicProperties(delivery_mode=2, content_type="application/json",
                                                          message_id=r["id"], correlation_id=payload.get("correlation_id")))
                    c.execute("UPDATE outbox SET published_at=?, attempts=attempts+1 WHERE id=?",
                              (datetime.now(timezone.utc).isoformat(), r["id"]))
                    token = correlation_id_var.set(payload.get("correlation_id") or "-")
                    log_event("event published", event_id=r["id"], routing_key=r["routing_key"])
                    correlation_id_var.reset(token)
                ch.close()
            _relay_state.update(connected=True, last_error=None)
            c.close()
        except Exception as exc:
            _relay_state.update(connected=False, last_error=str(exc))
            log_event("outbox relay waiting for broker", error=str(exc))
            conn = None
            time.sleep(2)


threading.Thread(target=outbox_relay, daemon=True, name="outbox-relay").start()


# ------------------------------------------------------------------ helpers
def owned_account(account_id: str, claims: dict) -> dict:
    acc = call_service("GET", f"{ACCOUNT_URL}/internal/accounts/{account_id}", headers=INTERNAL).json()
    if acc["user_id"] != claims["sub"]:
        log_event("forbidden account access", user_id=claims["sub"], account_id=account_id)
        raise ApiError(403, "FORBIDDEN", "You can only operate on your own accounts")
    return acc


def apply_op(payload: dict) -> dict:
    return call_service("POST", f"{ACCOUNT_URL}/internal/operations", json=payload, headers=INTERNAL, timeout=8).json()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ledger_row(c, account_id, typ, amount, balance_after, counterparty, reference, description, user_id):
    c.execute("INSERT INTO ledger VALUES(?,?,?,?,?,?,?,?,?,?,?)",
              (str(uuid.uuid4()), account_id, typ, amount, balance_after, counterparty, reference, description, user_id,
               correlation_id_var.get(), now_iso()))


def cents(v: float) -> int:
    return int(round(v * 100))


class AmountBody(BaseModel):
    account_id: str
    amount: float = Field(gt=0, le=10_000_000)
    requestId: str | None = Field(default=None, max_length=80, description="Optional idempotency key")
    description: str | None = Field(default=None, max_length=140)


class TransferBody(BaseModel):
    from_account: str
    to_account: str
    amount: float = Field(gt=0, le=10_000_000)
    requestId: str = Field(min_length=8, max_length=80, description="Client-generated idempotency key (e.g. a UUID)")
    description: str | None = Field(default=None, max_length=140)

    @field_validator("to_account")
    @classmethod
    def different(cls, v, info):
        if v == info.data.get("from_account"):
            raise ValueError("from_account and to_account must differ")
        return v


# ------------------------------------------------------------------ endpoints
@app.get("/health")
def health():
    c = db(); pending = c.execute("SELECT COUNT(*) FROM outbox WHERE published_at IS NULL").fetchone()[0]; c.close()
    return {"status": "ok", "service": "transaction-service", "database": "ok",
            "broker_connected": _relay_state["connected"], "outbox_pending": pending}


def _single(kind: str, body: AmountBody, authorization: str | None):
    claims = decode_token(authorization)
    owned_account(body.account_id, claims)
    op_id = f"{kind.lower()}:{body.requestId or uuid.uuid4()}"
    amount = cents(body.amount)
    res = apply_op({"op_id": op_id, "kind": kind, "amount_cents": amount, "account_id": body.account_id})
    if not res.get("replayed"):
        c = db()
        ledger_row(c, body.account_id, "DEPOSIT" if kind == "DEPOSIT" else "WITHDRAWAL", amount, res["balance_cents"],
                   None, op_id, body.description or kind.title(), claims["sub"])
        c.close()
    log_event(f"{kind.lower()} completed", user_id=claims["sub"], account_id=body.account_id, amount_cents=amount)
    return {"status": "completed", "type": kind, "account_id": body.account_id, "amount": amount / 100,
            "balance": res["balance_cents"] / 100, "reference": op_id, "idempotent_replay": res.get("replayed", False)}


@app.post("/transactions/deposit", status_code=201)
def deposit(body: AmountBody, authorization: str | None = Header(None)):
    return _single("DEPOSIT", body, authorization)


@app.post("/transactions/withdraw", status_code=201)
def withdraw(body: AmountBody, authorization: str | None = Header(None)):
    return _single("WITHDRAW", body, authorization)


@app.post("/transactions/transfer", status_code=201)
def transfer(body: TransferBody, authorization: str | None = Header(None)):
    claims = decode_token(authorization)
    amount = cents(body.amount)
    c = db()
    existing = c.execute("SELECT * FROM transfers WHERE request_id=?", (body.requestId,)).fetchone()
    if existing:
        same = (existing["user_id"], existing["from_account"], existing["to_account"], existing["amount_cents"]) == \
               (claims["sub"], body.from_account, body.to_account, amount)
        if not same:
            c.close()
            raise ApiError(409, "REQUEST_ID_REUSED", "requestId was already used for a different transfer")
        if existing["status"] == "COMPLETED":
            c.close()
            log_event("transfer replay - returning stored result", request_id=body.requestId)
            return json.loads(existing["result"]) | {"idempotent_replay": True}
        # PENDING (e.g. earlier attempt timed out): safe to retry - account-service de-duplicates by op_id.
    else:
        owned_account(body.from_account, claims)
        try:
            c.execute("INSERT INTO transfers(request_id,user_id,from_account,to_account,amount_cents,status,correlation_id,created_at)"
                      " VALUES(?,?,?,?,?,?,?,?)", (body.requestId, claims["sub"], body.from_account, body.to_account,
                                                   amount, "PENDING", correlation_id_var.get(), now_iso()))
        except sqlite3.IntegrityError:  # concurrent duplicate request
            c.close()
            raise ApiError(409, "TRANSFER_IN_PROGRESS", "A transfer with this requestId is already being processed")

    try:
        res = apply_op({"op_id": f"transfer:{body.requestId}", "kind": "TRANSFER", "amount_cents": amount,
                        "from_account": body.from_account, "to_account": body.to_account})
    except ApiError as err:
        if err.status < 500:  # business rejection (e.g. insufficient funds): release the requestId
            c.execute("DELETE FROM transfers WHERE request_id=? AND status='PENDING'", (body.requestId,))
        c.close()
        raise

    result = {"status": "completed", "request_id": body.requestId, "from_account": body.from_account,
              "to_account": body.to_account, "amount": amount / 100,
              "from_balance": res["from_balance_cents"] / 100, "to_balance": res["to_balance_cents"] / 100,
              "completed_at": now_iso()}
    event = {"event_id": str(uuid.uuid4()), "type": "transfer.completed", "occurred_at": result["completed_at"],
             "correlation_id": correlation_id_var.get(), "request_id": body.requestId, "user_id": claims["sub"],
             "to_user_id": res.get("to_owner"), "from_account": body.from_account, "to_account": body.to_account,
             "amount": amount / 100, "currency": "INR"}
    c.execute("BEGIN IMMEDIATE")
    c.execute("UPDATE transfers SET status='COMPLETED', result=? WHERE request_id=?", (json.dumps(result), body.requestId))
    desc = body.description or "Transfer"
    ledger_row(c, body.from_account, "TRANSFER_OUT", amount, res["from_balance_cents"], body.to_account,
               body.requestId, desc, claims["sub"])
    ledger_row(c, body.to_account, "TRANSFER_IN", amount, res["to_balance_cents"], body.from_account,
               body.requestId, desc, claims["sub"])
    c.execute("INSERT INTO outbox(id,routing_key,payload,created_at) VALUES(?,?,?,?)",
              (event["event_id"], "transfer.completed", json.dumps(event), now_iso()))
    c.execute("COMMIT")
    c.close()
    _relay_wakeup.set()  # publish asynchronously; the response does not wait for the notification
    log_event("transfer completed", user_id=claims["sub"], request_id=body.requestId, amount_cents=amount)
    return result | {"idempotent_replay": False}


def _parse_bound(value: str | None, end: bool) -> str | None:
    if not value:
        return None
    try:
        if len(value) == 10:  # YYYY-MM-DD; "to" is inclusive of the whole day
            d = datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
            return (d + timedelta(days=1) if end else d).isoformat()
        return datetime.fromisoformat(value).isoformat()
    except ValueError:
        raise ApiError(400, "INVALID_DATE", f"Invalid date '{value}'; use YYYY-MM-DD or ISO-8601")


def _statement_rows(account_id: str, frm: str | None, to: str | None, limit: int) -> list[dict]:
    sql, params = "SELECT * FROM ledger WHERE account_id=?", [account_id]
    if frm:
        sql += " AND created_at >= ?"; params.append(frm)
    if to:
        sql += " AND created_at < ?"; params.append(to)
    sql += " ORDER BY created_at DESC LIMIT ?"; params.append(limit)
    c = db(); rows = c.execute(sql, params).fetchall(); c.close()
    out = []
    for r in rows:
        credit = r["type"] in ("DEPOSIT", "TRANSFER_IN")
        out.append({"id": r["id"], "date": r["created_at"], "type": r["type"], "description": r["description"],
                    "amount": (r["amount_cents"] if credit else -r["amount_cents"]) / 100,
                    "running_balance": r["balance_after_cents"] / 100,
                    "counterparty_account": r["counterparty_account"], "reference": r["reference"]})
    return out


@app.get("/accounts/{account_id}/statement")
def statement(account_id: str, frm: str | None = Query(None, alias="from"), to: str | None = Query(None),
              limit: int = Query(200, ge=1, le=1000), authorization: str | None = Header(None)):
    claims = decode_token(authorization)
    acc = owned_account(account_id, claims)
    rows = _statement_rows(account_id, _parse_bound(frm, False), _parse_bound(to, True), limit)
    return {"account_id": account_id, "currency": acc["currency"], "current_balance": acc["balance"],
            "from": frm, "to": to, "count": len(rows), "transactions": rows}


@app.get("/transactions/recent")
def recent(account_id: str, limit: int = Query(3, ge=1, le=10), authorization: str | None = Header(None)):
    """User-scoped: used by the AI assistant's get_recent_transactions tool with the caller's own JWT."""
    claims = decode_token(authorization)
    owned_account(account_id, claims)
    return {"account_id": account_id, "transactions": _statement_rows(account_id, None, None, limit)}
