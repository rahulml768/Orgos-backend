"""Run a single authorized launch mission on a shortened local worker interval.

No global clock/config changes. Uses real claims, teams, result receipts and reporting.
The selected initiative's due dates must already be accelerated in the saved plan.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", required=True)
    parser.add_argument("--initiative-id", required=True)
    parser.add_argument("--interval-seconds", type=int, default=15)
    parser.add_argument("--max-wait-seconds", type=int, default=900)
    args = parser.parse_args()
    if not 5 <= args.interval_seconds <= 60 or not 60 <= args.max_wait_seconds <= 3600:
        raise ValueError("Worker interval must be 5-60s and runtime 60-3600s")
    from app.repositories.initiative_repository import InitiativeRepository
    from app.repositories.company_repository import CompanyRepository
    from app.services.company.initiative_runner import InitiativeRunner
    from app.db.client import supabase as db
    from app.core.config import LLM_PROVIDER

    company = CompanyRepository().get_by_id(args.company_id)
    if not company:
        raise ValueError("Workspace not found")
    plan = next((p for p in InitiativeRepository().with_steps(args.company_id)
                 if str(p["id"]) == args.initiative_id), None)
    if not plan or not plan.get("steps"):
        raise ValueError("Saved launch plan with steps required in this workspace")
    path = ROOT / "storage" / "launch-live-tests" / f"worker-{args.initiative_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    report = {"company_id": args.company_id, "initiative_id": args.initiative_id,
              "started_at": datetime.now(timezone.utc).isoformat(),
              "llm_provider": LLM_PROVIDER,
              "interval_seconds": args.interval_seconds, "ticks": [], "passed": False,
              "scope": "Local automatic worker, real application models/database/receipts; not deployed-worker proof."}

    def save():
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    deadline = time.monotonic() + args.max_wait_seconds
    try:
        while time.monotonic() < deadline:
            counts = InitiativeRunner().run_for_company(args.company_id, company=company,
                                                        initiative_id=args.initiative_id, limit=3)
            rows = InitiativeRepository().steps_for([args.initiative_id]).get(args.initiative_id, [])
            tick = {"at": datetime.now(timezone.utc).isoformat(), "counts": counts,
                    "steps": [{k: s.get(k) for k in ["id", "title", "owner", "status", "due_date",
                                                      "depends_on", "blocked_reason"]} for s in rows]}
            report["ticks"].append(tick)
            save()
            print(json.dumps(tick, ensure_ascii=False, default=str))
            if rows and all(s.get("status") == "done" for s in rows):
                report["passed"] = True
                break
            if any(s.get("status") == "blocked" for s in rows):
                report["error"] = "Launch step blocked; actual result retained for review"
                break
            time.sleep(args.interval_seconds)
        if not report["passed"] and not report.get("error"):
            report["error"] = "Worker deadline reached before all launch steps completed"
        report["steps"] = InitiativeRepository().steps_for([args.initiative_id]).get(args.initiative_id, [])
        report["receipts"] = db.table("department_signals").select("*").eq(
            "company_id", args.company_id).eq("initiative_id", args.initiative_id).eq(
            "kind", "INITIATIVE_STEP_RESULT").execute().data or []
        report["sessions"] = db.table("chat_sessions").select("id,title,external_ref").eq(
            "company_id", args.company_id).eq("external_ref", f"initiative:{args.initiative_id}").execute().data
        for session in report["sessions"]:
            report.setdefault("chat_messages", []).extend(db.table("chat_messages").select(
                "id,role,content,metadata,created_at").eq("session_id", session["id"]).order(
                "created_at").execute().data or [])
        step_ids = {str(s["id"]) for s in report["steps"]}
        reported_ids = {str((r.get("payload") or {}).get("step", {}).get("id"))
                        for r in report["receipts"] if r.get("outcome") == "reported"
                        and (r.get("payload") or {}).get("result", {}).get("status") == "done"}
        report["reported_steps_verified"] = bool(step_ids and step_ids <= reported_ids)
        report["passed"] = bool(report["passed"] and report["reported_steps_verified"]
                                and report.get("chat_messages"))
        if not report["passed"] and not report.get("error"):
            report["error"] = "Saved result receipts and same-thread delivery were not fully verified"
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        save()
    print(json.dumps({"passed": report["passed"], "error": report.get("error"), "report": str(path)}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
