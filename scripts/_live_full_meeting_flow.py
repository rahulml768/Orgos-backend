"""Temporary live scheduling harness; removed when the flow finishes."""
from __future__ import annotations

import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from live_quinn_chat_all import _api_json, login, stream_turn
from app.repositories.scheduling_request_repository import SchedulingRequestRepository
from app.services.inbox.gmail_inbox_sync import enable_for
from app.services.integrations.integration_service import IntegrationService


def api_put(path: str, token: str, payload: dict) -> dict:
    req = urllib.request.Request(
        "http://127.0.0.1:8000/api/v1" + path,
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="PUT",
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.loads(response.read().decode())


token = login()
me = _api_json("/auth/me", token).get("data") or {}
workspace = me.get("active_workspace") or me.get("session") or {}
company_id = workspace.get("active_company_id") or workspace.get("company_id")

reconciled = IntegrationService().reconcile_accounts(company_id, "gmail")
print(json.dumps({"gmail_reconciled": reconciled}), flush=True)

accounts_body = _api_json("/integrations/gmail/accounts", token)
accounts = accounts_body.get("data") or []
connected = [row for row in accounts if row.get("status") == "connected"]
if not connected:
    raise SystemExit("No connected Gmail account is visible to the backend")
account = next((row for row in connected if row.get("is_primary")), connected[0])
account_ref = str(account.get("account_ref") or "")
print(json.dumps({
    "gmail_connected": True,
    "account_ref": account_ref,
    "is_primary": bool(account.get("is_primary")),
}), flush=True)

autosend = api_put(
    "/integrations/gmail/scheduling-autosend",
    token,
    {"account_ref": account_ref, "enabled": True},
)
print(json.dumps({"scheduling_autosend": autosend.get("data")}), flush=True)

sync_state = enable_for(company_id, account_ref=account_ref, days=1)
print(json.dumps({"gmail_reply_reading_enabled": bool(sync_state)}), flush=True)

session = "d31a41e9-1134-4a6b-8311-e3c5f25cbf4c"
result = stream_turn(
    token,
    session,
    (
        "Gmail is connected now. Send the coffee-meeting time options to "
        "rahul.mittal@nucleoanalytics.com now. I explicitly authorize this send."
    ),
    210,
)
print(json.dumps({
    "session": session,
    "route": result.get("action"),
    "who": result.get("who"),
    "action_types": [a.get("type") for a in result.get("actions") or []],
    "reply": (result.get("reply") or "")[:1600],
    "error": result.get("error"),
}, ensure_ascii=False), flush=True)

request = SchedulingRequestRepository().open_for(
    company_id, "rahul.mittal@nucleoanalytics.com") or {}
print(json.dumps({
    "scheduling_request": {
        "id": request.get("id"),
        "status": request.get("status"),
        "round": request.get("round"),
        "options": request.get("options") or [],
        "reply_from": request.get("reply_from"),
        "thread_recorded": bool(request.get("thread_id")),
    },
}, ensure_ascii=False), flush=True)
