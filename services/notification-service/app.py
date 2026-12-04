"""notification-service: consumes transfer.completed and user.login events and records notifications.

Owns: notifications database (SQLite volume notification_data).
The queue is durable and messages are persistent, so if this service is down, events wait in RabbitMQ and are
processed on restart. Handlers are idempotent (event_id is unique), so redelivery never duplicates a record.
"""
import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone

import pika
from fastapi import FastAPI, Header, Query

from common import correlation_id_var, decode_token, log_event, setup_service

DB = os.getenv("NOTIFICATION_DB", "/data/notification.db")
RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/%2F")
EXCHANGE, QUEUE = "bank.events", "notification-service.events"
app = FastAPI(title="Notification Service", version="1.0.0")
setup_service(app)
state = {"consumer_connected": False, "processed": 0}


def db() -> sqlite3.Connection:
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    c = db()
    c.execute("""CREATE TABLE IF NOT EXISTS notifications(
        id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL, user_id TEXT NOT NULL, type TEXT NOT NULL,
        channel TEXT NOT NULL DEFAULT 'IN_APP', message TEXT NOT NULL, payload TEXT NOT NULL, correlation_id TEXT,
        created_at TEXT NOT NULL, UNIQUE(event_id, user_id))""")
    c.commit(); c.close()


init()


def messages_for(event: dict) -> list[tuple[str, str]]:
    if event["type"] == "transfer.completed":
        amt = f"INR {event['amount']:,.2f}"
        out = [(event["user_id"], f"Transfer of {amt} from account ...{event['from_account'][-4:]} to "
                                  f"...{event['to_account'][-4:]} completed (ref {event['request_id']}).")]
        if event.get("to_user_id") and event["to_user_id"] != event["user_id"]:
            out.append((event["to_user_id"], f"You received {amt} into account ...{event['to_account'][-4:]}."))
        return out
    if event["type"] == "user.login":
        return [(event["user_id"], f"New login to your account at {event['occurred_at']}.")]
    return []


def handle(ch, method, props, body):
    try:
        event = json.loads(body)
        token = correlation_id_var.set(event.get("correlation_id") or props.correlation_id or "-")
        c = db()
        for user_id, message in messages_for(event):
            c.execute("INSERT OR IGNORE INTO notifications(event_id,user_id,type,message,payload,correlation_id,created_at)"
                      " VALUES(?,?,?,?,?,?,?)", (event["event_id"], user_id, event["type"], message, json.dumps(event),
                                                 event.get("correlation_id"), datetime.now(timezone.utc).isoformat()))
        c.commit(); c.close()
        state["processed"] += 1
        log_event("notification recorded", event_id=event["event_id"], event_type=event["type"])
        correlation_id_var.reset(token)
        ch.basic_ack(delivery_tag=method.delivery_tag)
    except Exception as exc:
        log_event("event handling failed; message dead-lettered", error=str(exc))
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)


def consume() -> None:
    while True:
        try:
            conn = pika.BlockingConnection(pika.URLParameters(RABBITMQ_URL))
            ch = conn.channel()
            ch.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
            ch.exchange_declare("bank.events.dlx", exchange_type="fanout", durable=True)
            ch.queue_declare("notification-service.dead-letter", durable=True)
            ch.queue_bind("notification-service.dead-letter", "bank.events.dlx")
            ch.queue_declare(QUEUE, durable=True, arguments={"x-dead-letter-exchange": "bank.events.dlx"})
            for key in ("transfer.completed", "user.login"):
                ch.queue_bind(QUEUE, EXCHANGE, routing_key=key)
            ch.basic_qos(prefetch_count=10)
            ch.basic_consume(QUEUE, on_message_callback=handle)
            state["consumer_connected"] = True
            log_event("consumer connected", queue=QUEUE)
            ch.start_consuming()
        except Exception as exc:
            state["consumer_connected"] = False
            log_event("consumer waiting for broker", error=str(exc))
            time.sleep(3)


threading.Thread(target=consume, daemon=True, name="consumer").start()


@app.get("/health")
def health():
    c = db(); c.execute("SELECT 1"); c.close()
    return {"status": "ok", "service": "notification-service", "database": "ok", **state}


@app.get("/notifications")
def list_notifications(type: str | None = Query(None), limit: int = Query(50, ge=1, le=500),
                       authorization: str | None = Header(None)):
    claims = decode_token(authorization)
    sql, params = "SELECT id,event_id,user_id,type,channel,message,correlation_id,created_at FROM notifications WHERE 1=1", []
    if claims.get("role") != "ADMIN":  # customers only see their own notifications
        sql += " AND user_id=?"; params.append(claims["sub"])
    if type:
        sql += " AND type=?"; params.append(type)
    sql += " ORDER BY id DESC LIMIT ?"; params.append(limit)
    c = db(); rows = c.execute(sql, params).fetchall(); c.close()
    return [dict(r) for r in rows]
