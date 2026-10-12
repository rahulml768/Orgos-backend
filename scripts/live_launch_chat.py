"""Send a launch rehearsal through the authenticated Alex SSE route and save evidence.

Uses the configured owner's JWT with the normal authentication and workspace checks.
The token stays in memory. This is a real HTTP/chat test, not a normal browser login.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from uuid import uuid4

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--prompt-file", type=Path, required=True)
    parser.add_argument("--session-id")
    parser.add_argument("--run-id", default=uuid4().hex[:10])
    args = parser.parse_args()
    from app.core.jwt_utils import create_access_token
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.chat_repository import ChatSessionRepository
    from app.repositories.user_repository import UserRepository

    company = CompanyRepository().get_by_id(args.company_id)
    if not company:
        raise ValueError("Workspace not found")
    owner = UserRepository().get_by_user_id(str(company["owner_id"]))
    if not owner:
        raise ValueError("Workspace owner not found")
    headers = {"Authorization": "Bearer " + create_access_token(
        user_id=str(owner["id"]), email=owner["email"])}
    base = args.base_url.rstrip("/") + "/api/v1"
    prompt = args.prompt_file.read_text(encoding="utf-8-sig").strip()
    path = ROOT / "storage" / "launch-live-tests" / f"chat-{args.run_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    report = {"company_id": args.company_id, "base_url": args.base_url,
              "run_id": args.run_id, "prompt": prompt, "events": [], "passed": False,
              "scope": "Authenticated HTTP SSE with real models/database; harness JWT; no browser-login claim."}

    def save():
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    try:
        response = requests.get(base + "/auth/me", headers=headers, timeout=30)
        report["auth_code"] = response.status_code
        response.raise_for_status()
        workspace = (response.json().get("data") or {}).get("active_workspace") or {}
        if str(workspace.get("active_company_id")) != args.company_id:
            raise ValueError("Owner's active workspace differs; not switching their workspace")
        sid = args.session_id
        if not sid:
            response = requests.post(base + "/chat/sessions", headers=headers, timeout=30)
            response.raise_for_status()
            sid = response.json()["data"]["id"]
            ChatSessionRepository().update_title(sid, f"Launch live demo {args.run_id}")
        report["session_id"] = sid
        save()
        print(json.dumps({"phase": "sending_launch_chat", "session_id": sid, "report": str(path)}))
        with requests.post(base + "/chat/message/stream", headers=headers,
                           json={"message": prompt, "session_id": sid, "auto_mode": True,
                                 "documents_enabled": True,
                                 "local_time": "Saturday, 10 October 2026, Asia/Calcutta"},
                           stream=True, timeout=(15, 90)) as response:
            report["chat_code"] = response.status_code
            response.raise_for_status()
            for line in response.iter_lines(decode_unicode=True):
                if not line or not line.startswith("data: "):
                    continue
                raw = line[6:]
                if raw == "[DONE]":
                    report["stream_completed"] = True
                    continue
                event = json.loads(raw)
                report["events"].append(event)
                if event.get("type") in ("status", "action", "error"):
                    print(json.dumps(event, ensure_ascii=False, default=str))
                if event.get("type") == "error":
                    raise RuntimeError(event.get("message") or "Chat stream failed")
                save()
        response = requests.get(base + f"/chat/sessions/{sid}/messages", headers=headers, timeout=30)
        response.raise_for_status()
        rows = response.json()["data"]
        report["persisted_messages"] = rows
        actions = [e.get("action") or {} for e in report["events"] if e.get("type") == "action"]
        report["action_types"] = [a.get("type") for a in actions]
        report["initiative_ids"] = list(dict.fromkeys(str(a["initiative_id"]) for a in actions
                                                       if a.get("initiative_id")))
        report["streamed_reply"] = "".join(e.get("content") or "" for e in report["events"]
                                           if e.get("type") == "token")
        report["passed"] = bool(report.get("stream_completed") and report["streamed_reply"]
                                and any(row["role"] == "user" and row["content"] == prompt for row in rows)
                                and any(row["role"] == "assistant" and row.get("content") for row in rows)
                                and not any(a.get("type") in ("error", "agent_failed") for a in actions))
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        save()
    print(json.dumps({k: report.get(k) for k in ["passed", "session_id", "initiative_ids",
                                                "action_types", "error"]}, ensure_ascii=False))
    print(str(path))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
