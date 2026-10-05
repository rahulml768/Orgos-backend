"""Authenticated Alex chat HTTP/SSE test with real workspace data and models.

Run against a locally served API with --lifespan off to avoid starting global jobs.
The configured application signing key must match the target server. No token is saved.
"""
import argparse
import json
from pathlib import Path
import sys
from uuid import uuid4

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8766")
    parser.add_argument("--session-id")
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
        user_id=str(company["owner_id"]), email=owner["email"])}
    base = args.base_url.rstrip("/") + "/api/v1"
    run = uuid4().hex[:10]
    path = ROOT / "storage" / "sales-live-tests" / f"alex-chat-http-{run}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    report = {"base_url": args.base_url, "company_id": args.company_id,
              "scope": "Actual authenticated HTTP chat route, real models and workspace DB; no frontend browser test.",
              "events": [], "passed": False}
    def save():
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    try:
        response = requests.get(base + "/auth/me", headers=headers, timeout=30)
        report["auth_code"] = response.status_code
        if response.status_code != 200:
            raise RuntimeError(f"Target rejected the configured login token ({response.status_code})")
        workspace = ((response.json().get("data") or {}).get("active_workspace") or {})
        if workspace.get("active_company_id") != args.company_id:
            raise ValueError("Owner's active workspace differs; not changing their session")
        sid = args.session_id
        if not sid:
            response = requests.post(base + "/chat/sessions", headers=headers, timeout=30)
            response.raise_for_status()
            sid = response.json()["data"]["id"]
            ChatSessionRepository().update_title(sid, f"Sales loop live test {run}")
        report["session_id"] = sid
        prompt = ("Sales ka actual saved pipeline status Sam se check karke batao. "
                  "Agar is thread mein automatic Sales update hai to uske blockers aur next owner bhi batao. "
                  "Yeh live chat test hai: read-only, koi customer email, approval, lead ya settings create/change mat karna.")
        with requests.post(base + "/chat/message/stream", headers=headers,
                           json={"message": prompt, "session_id": sid, "auto_mode": True},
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
                if event.get("type") in ("error",):
                    raise RuntimeError(event.get("message") or "Chat stream failed")
                save()
        response = requests.get(base + f"/chat/sessions/{sid}/messages", headers=headers, timeout=30)
        response.raise_for_status()
        rows = response.json()["data"]
        report["persisted_messages"] = rows
        assistant = next((row for row in reversed(rows) if row["role"] == "assistant"), None)
        report["output"] = (assistant or {}).get("content")
        report["streamed_reply"] = "".join(e.get("content") or "" for e in report["events"] if e.get("type") == "token")
        actions = [e.get("action") or {} for e in report["events"] if e.get("type") == "action"]
        report["action_types"] = [a.get("type") for a in actions]
        report["sales_routed"] = any("sales_analyst" in json.dumps(e) or '"agent": "Sam"' in json.dumps(e)
                                     for e in report["events"])
        report["pipeline_tool_verified"] = any(
            a.get("type") == "department_delegated" and any(
                str(tool).startswith("pipeline_status") for tool in a.get("tools_used") or [])
            for a in actions)
        report["passed"] = bool(report.get("stream_completed") and report.get("output")
                                and report["streamed_reply"] and report["sales_routed"]
                                and report["pipeline_tool_verified"]
                                and any(row["role"] == "user" and row["content"] == prompt for row in rows)
                                and not any(a.get("type") in ("error", "agent_failed", "anomaly_detected") for a in actions))
    except Exception as exc:
        report["error"] = str(exc)
    finally:
        save()
    print(json.dumps({"passed": report["passed"], "session_id": report.get("session_id"),
                      "action_types": report.get("action_types"), "error": report.get("error"),
                      "report": str(path)}))
    return not report["passed"]


if __name__ == "__main__":
    raise SystemExit(main())
