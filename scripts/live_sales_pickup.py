"""Request one bounded Sales retry and observe the deployed heartbeat consume it.

This script never calls DepartmentLoop or an employee. Run local API servers with
lifespan disabled so the observed signal is produced only by the deployed worker.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", required=True)
    parser.add_argument("--request", action="store_true", help="Queue the owner-authorized bounded retry")
    parser.add_argument("--discovery", action="store_true", help="Observe fresh buyer discovery instead of backlog retry")
    parser.add_argument("--lead-id", action="append", default=[], help="Retry only these saved buyer IDs (max 3)")
    parser.add_argument("--max-wait-seconds", type=int, default=900)
    args = parser.parse_args()
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.department_repository import DepartmentRepository
    from app.repositories.department_signal_repository import DepartmentSignalRepository
    from app.repositories.chat_repository import ChatMessageRepository, ChatSessionRepository

    companies = CompanyRepository()
    company = companies.get_by_id(args.company_id)
    if not company:
        raise ValueError("Workspace not found")
    dept = next(d for d in DepartmentRepository().get_by_company(args.company_id)
                if d["name"] == "Sales" and d.get("status", "active") == "active")
    guards = dict(company.get("guardrails") or {})
    policy = dict(guards.get("sales_delivery") or {})
    if policy.get("enabled") is not True:
        raise ValueError("Sales must already be enabled; this probe does not enable it")
    request_key = "discovery_requested_at" if args.discovery else "resume_requested_at"
    claim = "sales-discovery" if args.discovery else "sales-resume"
    trigger = "owner_discovery" if args.discovery else "owner_retry"
    if args.request:
        if args.lead_id:
            if args.discovery or len(set(args.lead_id)) > 3:
                raise ValueError("Selected retries accept at most three saved leads, without --discovery")
            from app.repositories.lead_repository import LeadRepository
            from app.services.outreach.sales_work import business_leads
            eligible = {str(l["id"]) for l in business_leads(
                LeadRepository().list_for_company(args.company_id, limit=2000))
                if l.get("status") in ("researched", "qualified") and not l.get("do_not_contact")
                and l.get("email_verified") is not False}
            if not set(args.lead_id) <= eligible:
                raise ValueError("Selected IDs must be eligible business leads in this workspace")
            policy["resume_lead_ids"] = list(dict.fromkeys(args.lead_id))
        elif not args.discovery:
            policy.pop("resume_lead_ids", None)
        policy[request_key] = datetime.now(timezone.utc).isoformat()
        guards["sales_delivery"] = policy
        saved = companies.update(args.company_id, {"guardrails": guards})
        if ((saved.get("guardrails") or {}).get("sales_delivery") or {}).get(request_key) != policy[request_key]:
            raise RuntimeError("Could not save the retry request")
    requested = datetime.fromisoformat(policy[request_key])
    sid = str(uuid5(NAMESPACE_URL, f"{claim}:{args.company_id}:{dept['id']}:{requested.isoformat()}"))
    path = ROOT / "storage" / "sales-live-tests" / f"sales-pickup-{sid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    report = {"company_id": args.company_id, "requested_at": requested.isoformat(),
              "signal_id": sid, "scope": "Observer only after queueing; no local worker or agent execution.",
              "passed": False}
    def save():
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    start, last_log = time.monotonic(), 0
    try:
        while time.monotonic()-start < args.max_wait_seconds:
            signal = DepartmentSignalRepository().get_by_id(sid)
            if signal:
                if signal["company_id"] != args.company_id:
                    raise RuntimeError("Signal belongs to another workspace")
                report["signal"] = signal
                payload = signal.get("payload") or {}
                refs = payload.get("chat") or {}
                if payload.get("report_status") == "posted" and refs.get("message_id"):
                    message = ChatMessageRepository().get_by_id(refs["message_id"])
                    session = ChatSessionRepository().get_session(refs["session_id"], args.company_id)
                    report.update(chat_message=message, chat_session=session)
                    report["passed"] = bool(message and session and message["role"] == "assistant"
                        and (message.get("metadata") or {}).get("department_signal_id") == sid
                        and session.get("session_kind") == "alex"
                        and payload.get("trigger") == trigger and signal.get("outcome"))
                    break
            if time.monotonic()-last_log > 40:
                print(json.dumps({"phase": "waiting_for_deployed_worker", "signal_id": sid,
                                  "seen": bool(signal), "elapsed_seconds": round(time.monotonic()-start)}))
                last_log = time.monotonic()
            save()
            time.sleep(5)
        if not report["passed"]:
            report["error"] = "No complete worker-and-chat receipt observed before the probe deadline"
    except Exception as exc:
        report["error"] = str(exc)
    finally:
        report["seconds"] = round(time.monotonic()-start, 2)
        save()
    print(json.dumps({"passed": report["passed"], "signal_id": sid,
                      "outcome": (report.get("signal") or {}).get("outcome"),
                      "chat": ((report.get("signal") or {}).get("payload") or {}).get("chat"),
                      "error": report.get("error"), "report": str(path)}))
    return not report["passed"]


if __name__ == "__main__":
    raise SystemExit(main())
