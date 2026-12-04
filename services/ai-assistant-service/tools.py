"""Function-calling tools for the transaction-explanation use case.

The model never receives transaction data up front. It must *request* get_recent_transactions(account_id, limit);
this module then
  1. validates the tool name and JSON arguments against the schema,
  2. checks the requested account is in the caller's own account list (from account-service, using the caller's JWT),
  3. executes the call against transaction-service with the caller's JWT (which re-checks ownership -> 403),
  4. minimises the data (counterparty accounts masked to last 4 digits) before it goes back to the model.
"""
from __future__ import annotations

import json

from common import ApiError, call_service, log_event
from settings import settings

TOOL_NAME = "get_recent_transactions"
TOOLS = [{
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": "Return the most recent transactions (newest first) for one of the signed-in customer's own accounts.",
        "parameters": {
            "type": "object",
            "properties": {
                "account_id": {"type": "string", "description": "One of the customer's own account IDs."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10, "description": "How many transactions (default 3)."},
            },
            "required": ["account_id"],
            "additionalProperties": False,
        },
    },
}]


def own_account_ids(authorization: str) -> list[str]:
    accounts = call_service("GET", f"{settings.account_url}/accounts", headers={"Authorization": authorization}).json()
    return [a["account_id"] for a in accounts]


def _mask_account(acc: str | None) -> str | None:
    return f"...{acc[-4:]}" if acc else None


def execute(tool_call: dict, authorization: str, own_ids: list[str], user_id: str) -> tuple[dict, dict]:
    """Returns (result sent back to the model, trace entry for the response/audit)."""
    fn = tool_call.get("function") or {}
    name, raw_args = fn.get("name"), fn.get("arguments") or "{}"
    trace = {"tool_call_id": tool_call.get("id"), "name": name, "arguments": raw_args, "ownership_validated": False}
    if name != TOOL_NAME:
        trace["outcome"] = "UNKNOWN_TOOL"
        return {"error": "UNKNOWN_TOOL", "message": f"Tool {name} does not exist"}, trace
    try:
        args = json.loads(raw_args)
        account_id = str(args["account_id"]).strip()
        limit = max(1, min(10, int(args.get("limit", 3))))
    except (ValueError, KeyError, TypeError):
        trace["outcome"] = "INVALID_ARGUMENTS"
        return {"error": "INVALID_ARGUMENTS", "message": "account_id (string) is required; limit must be 1-10"}, trace
    trace["arguments"] = {"account_id": account_id, "limit": limit}
    if account_id not in own_ids:
        trace["outcome"] = "ACCESS_DENIED"
        log_event("tool call denied - account not owned by caller", user_id=user_id, tool=name)
        return {"error": "ACCESS_DENIED", "message": "That account does not belong to the signed-in customer."}, trace
    trace["ownership_validated"] = True
    try:
        data = call_service("GET", f"{settings.transaction_url}/transactions/recent",
                            params={"account_id": account_id, "limit": limit}, headers={"Authorization": authorization}).json()
    except ApiError as err:
        trace["outcome"] = f"DOWNSTREAM_{err.status}"
        return {"error": err.code, "message": err.message}, trace
    rows = [{"date": t["date"][:16].replace("T", " "), "type": t["type"], "amount_inr": t["amount"],
             "balance_after_inr": t["running_balance"], "counterparty": _mask_account(t.get("counterparty_account")),
             "description": t.get("description")} for t in data["transactions"]]
    trace.update(outcome="EXECUTED", rows_returned=len(rows))
    log_event("tool executed", tool=name, rows=len(rows), user_id=user_id)
    return {"account": _mask_account(account_id), "transactions": rows}, trace
