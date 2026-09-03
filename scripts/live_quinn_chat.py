"""Hit live /chat/message with hard Quinn cases. One new session each."""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request

sys.stdout.reconfigure(line_buffering=True)

TOKEN = open("_live_token.txt", encoding="utf-8").read().strip()
BASE = "http://127.0.0.1:8000/api/v1"

CASES = [
    ("hire", "ek naya content writer hire karna hai"),
    ("calendar", "hamara posting calendar agle hafte ka bana do"),
    ("reply", "Draft a reply to this Instagram comment: do you support Slack?"),
    ("adapt", "adapt our launch post for Instagram — text only, no new image"),
    ("ads", "instagram ads ki performance kaisi hai last 7 days"),
    ("hrQuinn", "Quinn, source 10 candidates for the AE role"),
]


def api(path: str, payload=None, timeout=75):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(
        BASE + path,
        data=data,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
        method="GET" if payload is None else "POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def main():
    print(f"LIVE CHAT {len(CASES)} cases", flush=True)
    for i, (tag, msg) in enumerate(CASES, 1):
        t0 = time.time()
        try:
            sess = api("/chat/sessions", {})
            sid = (sess.get("data") or sess).get("id")
            out = api("/chat/message", {"message": msg, "session_id": sid}, timeout=80)
            inner = out.get("data") or out
            reply = (
                inner.get("content")
                or inner.get("reply")
                or inner.get("message")
                or json.dumps(inner)[:280]
            )
            actions = inner.get("actions") or []
            types = [a.get("type") for a in actions][:8]
            print(f"{i} {tag} {time.time()-t0:.0f}s keys={list(inner.keys())[:10]} "
                  f"actions={types}", flush=True)
            print(f"  Q: {msg[:80]}", flush=True)
            print(f"  A: {str(reply).replace(chr(10), ' ')[:260]}", flush=True)
        except Exception as e:
            extra = ""
            if isinstance(e, urllib.error.HTTPError):
                extra = e.read().decode()[:240]
            print(f"{i} {tag} {time.time()-t0:.0f}s ERROR {type(e).__name__} {e} {extra}",
                  flush=True)


if __name__ == "__main__":
    main()
