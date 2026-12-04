"""ai-assistant-service's own store (SQLite volume ai_data): audit log, escalations, ingestion state.

The audit log is written twice: to SQLite (queryable via GET /ai/audit) and appended to a JSON-lines file
(/data/audit.jsonl) for shipping to a SIEM. Every text field is re-masked before it is stored.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone

from guardrails import mask_pii
from settings import settings

_lock = threading.Lock()


def db() -> sqlite3.Connection:
    c = sqlite3.connect(settings.db_path, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
    os.makedirs(os.path.dirname(settings.db_path) or ".", exist_ok=True)
    c = db()
    c.execute("""CREATE TABLE IF NOT EXISTS audit(
        id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, user_id TEXT, role TEXT, correlation_id TEXT, endpoint TEXT,
        prompt_template TEXT, model_deployment TEXT, embedding_deployment TEXT,
        prompt_tokens INTEGER DEFAULT 0, completion_tokens INTEGER DEFAULT 0, reasoning_tokens INTEGER DEFAULT 0,
        total_tokens INTEGER DEFAULT 0, embedding_tokens INTEGER DEFAULT 0,
        retrieved_sources TEXT, guardrail_outcome TEXT, guardrail_details TEXT, status TEXT, confidence REAL,
        escalated INTEGER DEFAULT 0, tool_calls TEXT, question_masked TEXT, latency_ms INTEGER, parameters TEXT,
        experiment INTEGER DEFAULT 0)""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(timestamp)")
    c.execute("""CREATE TABLE IF NOT EXISTS escalations(
        id TEXT PRIMARY KEY, created_at TEXT, user_id TEXT, correlation_id TEXT, reason TEXT, question_masked TEXT,
        status TEXT DEFAULT 'OPEN')""")
    c.execute("""CREATE TABLE IF NOT EXISTS ingested_documents(
        collection TEXT, blob_name TEXT, etag TEXT, content_sha256 TEXT, chunk_size INTEGER, chunk_overlap INTEGER,
        chunk_count INTEGER, ingested_at TEXT, PRIMARY KEY(collection, blob_name))""")
    c.commit(); c.close()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def write_audit(entry: dict) -> str:
    """entry keys follow the audit table columns. Free-text is re-masked defensively."""
    entry = dict(entry)
    entry.setdefault("id", str(uuid.uuid4()))
    entry.setdefault("timestamp", now_iso())
    if entry.get("question_masked"):
        entry["question_masked"] = mask_pii(entry["question_masked"])[0]
    for k in ("retrieved_sources", "guardrail_details", "tool_calls", "parameters"):
        if k in entry and not isinstance(entry[k], str):
            entry[k] = json.dumps(entry[k], default=str)
    cols = list(entry)
    with _lock:
        c = db()
        c.execute(f"INSERT INTO audit({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [entry[k] for k in cols])
        c.commit(); c.close()
        with open(settings.audit_log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, default=str) + "\n")
    return entry["id"]


def read_audit(limit: int = 50, user_id: str | None = None, outcome: str | None = None) -> list[dict]:
    sql, params = "SELECT * FROM audit WHERE 1=1", []
    if user_id:
        sql += " AND user_id=?"; params.append(user_id)
    if outcome:
        sql += " AND guardrail_outcome=?"; params.append(outcome)
    sql += " ORDER BY timestamp DESC LIMIT ?"; params.append(limit)
    c = db(); rows = c.execute(sql, params).fetchall(); c.close()
    out = []
    for r in rows:
        d = dict(r)
        for k in ("retrieved_sources", "guardrail_details", "tool_calls", "parameters"):
            if d.get(k):
                try:
                    d[k] = json.loads(d[k])
                except ValueError:
                    pass
        out.append(d)
    return out


def usage_summary(include_experiments: bool = False) -> dict:
    where = "" if include_experiments else "AND experiment=0"
    c = db()
    row = c.execute(f"""SELECT COUNT(*) n, AVG(prompt_tokens) p, AVG(completion_tokens) co, AVG(reasoning_tokens) r,
        AVG(total_tokens) t, AVG(embedding_tokens) e, SUM(total_tokens) st, SUM(embedding_tokens) se, AVG(latency_ms) l
        FROM audit WHERE total_tokens > 0 {where}""").fetchone()
    by_endpoint = [dict(r) for r in c.execute(f"""SELECT endpoint, COUNT(*) calls, AVG(prompt_tokens) avg_prompt_tokens,
        AVG(completion_tokens) avg_completion_tokens, AVG(total_tokens) avg_total_tokens FROM audit
        WHERE total_tokens > 0 {where} GROUP BY endpoint""").fetchall()]
    outcomes = {r[0]: r[1] for r in c.execute("SELECT guardrail_outcome, COUNT(*) FROM audit GROUP BY guardrail_outcome")}
    c.close()
    n = row["n"] or 0
    p, co, e = row["p"] or 0, row["co"] or 0, row["e"] or 0
    per_q = (p * settings.chat_input_price_per_1m + co * settings.chat_output_price_per_1m + e * settings.embedding_price_per_1m) / 1e6
    return {
        "model_calls_measured": n,
        "average_tokens_per_question": {"prompt": round(p, 1), "completion": round(co, 1),
                                        "of_which_reasoning": round(row["r"] or 0, 1),
                                        "total_chat": round(row["t"] or 0, 1), "embedding": round(e, 1)},
        "total_tokens_logged": {"chat": row["st"] or 0, "embedding": row["se"] or 0},
        "average_latency_ms": round(row["l"] or 0),
        "pricing_usd_per_1m_tokens": {"chat_input": settings.chat_input_price_per_1m,
                                      "chat_output": settings.chat_output_price_per_1m,
                                      "embedding": settings.embedding_price_per_1m},
        "estimated_cost_usd": {"per_question": round(per_q, 6), "per_1000_questions": round(per_q * 1000, 4)},
        "by_endpoint": by_endpoint,
        "guardrail_outcomes": outcomes,
        "formula": "per_1000 = 1000 * (avg_prompt*in_price + avg_completion*out_price + avg_embedding*emb_price) / 1e6",
    }


def add_escalation(user_id: str, correlation_id: str, reason: str, question_masked: str) -> str:
    eid = "ESC-" + uuid.uuid4().hex[:8].upper()
    c = db()
    c.execute("INSERT INTO escalations VALUES(?,?,?,?,?,?,?)",
              (eid, now_iso(), user_id, correlation_id, reason, mask_pii(question_masked)[0], "OPEN"))
    c.commit(); c.close()
    return eid


def list_escalations(limit: int = 50) -> list[dict]:
    c = db(); rows = c.execute("SELECT * FROM escalations ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall(); c.close()
    return [dict(r) for r in rows]


def ingestion_state(collection: str) -> dict[str, dict]:
    c = db()
    rows = c.execute("SELECT * FROM ingested_documents WHERE collection=?", (collection,)).fetchall()
    c.close()
    return {r["blob_name"]: dict(r) for r in rows}


def save_ingestion(collection, blob_name, etag, sha, size, overlap, count) -> None:
    c = db()
    c.execute("INSERT OR REPLACE INTO ingested_documents VALUES(?,?,?,?,?,?,?,?)",
              (collection, blob_name, etag, sha, size, overlap, count, now_iso()))
    c.commit(); c.close()


def delete_ingestion(collection, blob_name) -> None:
    c = db(); c.execute("DELETE FROM ingested_documents WHERE collection=? AND blob_name=?", (collection, blob_name)); c.commit(); c.close()


class RateLimiter:
    """Per-user sliding 60-second window (in memory - single replica; use Redis when scaling out)."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def check(self, user_id: str) -> tuple[bool, int, int]:
        now = time.monotonic()
        with self.lock:
            q = self.hits[user_id]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.per_minute:
                return False, 0, int(60 - (now - q[0])) + 1
            q.append(now)
            return True, self.per_minute - len(q), 0
