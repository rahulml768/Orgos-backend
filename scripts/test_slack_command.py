"""
Simulate a Slack `/orgos` slash command against the backend — no Slack needed.

Builds the exact form payload Slack sends, signs it with SLACK_SIGNING_SECRET the way
Slack does (v0 HMAC-SHA256 over "v0:<ts>:<raw-body>"), and POSTs it to the messaging
endpoint. Use it to test the inbound path locally or against a deployed backend.

    # local
    python scripts/test_slack_command.py --text "marketing: write a launch post"

    # deployed
    python scripts/test_slack_command.py --base https://your-backend.example.com \
        --text "what should I focus on today?"

The endpoint ACKs immediately (that's what prints). Alex's REAL answer is posted
asynchronously to `response_url`, so to actually SEE it, grab a free capture URL from
https://webhook.site and pass it:

    python scripts/test_slack_command.py --text "hi" --response-url https://webhook.site/<id>

Preconditions (otherwise you'll get the "workspace isn't linked" reply):
  * SLACK_SIGNING_SECRET set in .env (same value the backend uses).
  * Slack connected in OrgOS -> Integrations for exactly one company, OR that company's
    integrations row has external_workspace_id == --team-id.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import time
from urllib.parse import urlencode

import httpx
from dotenv import load_dotenv

load_dotenv()

import os

PATH = "/api/v1/messaging/slack/command"


def build_form(text: str, team_id: str, response_url: str) -> str:
    """The subset of Slack's slash-command form that the adapter actually reads."""
    return urlencode({
        "token": "test-token",
        "team_id": team_id,
        "team_domain": "test-workspace",
        "channel_id": "C_TEST",
        "channel_name": "general",
        "user_id": "U_TEST",
        "user_name": "rahul",
        "command": "/orgos",
        "text": text,
        "response_url": response_url,
        "trigger_id": "test-trigger",
    })


def sign(secret: str, ts: str, body: str) -> str:
    base = f"v0:{ts}:{body}".encode()
    return "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", required=True, help="what you'd type after /orgos")
    ap.add_argument("--base", default="http://localhost:8000", help="backend base URL")
    ap.add_argument("--team-id", default="T_TEST", help="Slack team/workspace id")
    ap.add_argument("--response-url", default="", help="webhook.site URL to capture Alex's real reply")
    ap.add_argument("--bad-signature", action="store_true", help="send a wrong signature (expect 401)")
    args = ap.parse_args()

    secret = os.getenv("SLACK_SIGNING_SECRET")
    if not secret:
        print("SLACK_SIGNING_SECRET is not set — the backend rejects every request without it.")
        return 2

    body = build_form(args.text, args.team_id, args.response_url)
    ts = str(int(time.time()))
    sig = sign(secret, ts, body)
    if args.bad_signature:
        sig = "v0=" + "0" * 64

    url = args.base.rstrip("/") + PATH
    print(f"POST {url}\n  /orgos {args.text}\n")

    res = httpx.post(
        url,
        content=body,  # must be the EXACT bytes we signed
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Slack-Request-Timestamp": ts,
            "X-Slack-Signature": sig,
        },
        timeout=30,
    )

    print(f"status: {res.status_code}")
    print(f"body  : {res.text[:600]}")

    if res.status_code == 401:
        print("\n-> Signature rejected. SLACK_SIGNING_SECRET here != the backend's.")
    elif "isn't linked" in res.text:
        print("\n-> Reached Alex's gateway, but no company is linked to this workspace.")
        print("   Connect Slack in OrgOS -> Integrations, or set external_workspace_id "
              f"= {args.team_id!r} on that company's slack integrations row.")
    elif "On it" in res.text:
        print("\n-> Ack received. Alex is now running in the background.")
        if args.response_url:
            print(f"   Her real answer will POST to {args.response_url} in ~5-30s.")
        else:
            print("   No --response-url given, so the real answer has nowhere to land "
                  "(the backend logs a warning and drops it). Pass one to see it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
