"""Send one owner-only demo automatically after the selected mission's work is reported.

Polls only the chosen tenant/initiative. The existing Sales probe enforces the sender,
recipient, one-send limit, confirmed mailbox receipt and stopped internal fixtures.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", required=True)
    parser.add_argument("--initiative-id", required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--self-test-email", required=True)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    from app.db.client import supabase as db
    from app.repositories.chat_repository import ChatSessionRepository
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.initiative_repository import InitiativeRepository
    from app.repositories.user_repository import UserRepository
    from app.core.config import LLM_PROVIDER

    if not args.run_id.replace("-", "").replace("_", "").isalnum():
        raise ValueError("Run id must contain only letters, digits, underscores or hyphens")
    company = CompanyRepository().get_by_id(args.company_id)
    if not company:
        raise ValueError("Workspace not found")
    owner = UserRepository().get_by_user_id(str(company["owner_id"])) or {}
    if args.self_test_email.strip().lower() != str(owner.get("email") or "").lower():
        raise ValueError("Automatic rehearsal delivery must target the exact owner")
    session = ChatSessionRepository().get_session(args.session_id, args.company_id)
    if not session or session.get("external_ref") != f"initiative:{args.initiative_id}":
        raise ValueError("Delivery report must use this initiative's owned Alex session")
    directory = ROOT / "storage" / "launch-live-tests"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"delivery-after-ready-{args.run_id}.json"
    report = {"company_id": args.company_id, "initiative_id": args.initiative_id,
              "session_id": args.session_id, "llm_provider": LLM_PROVIDER,
              "started_at": datetime.now(timezone.utc).isoformat(), "passed": False,
              "scope": "Local automatic mission-to-owner-email rehearsal; no customer acquisition claim."}

    def save():
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    save()
    try:
        deadline = time.monotonic() + 1800
        while time.monotonic() < deadline:
            plan = InitiativeRepository().get_by_id(args.initiative_id)
            if not plan or str(plan.get("company_id")) != args.company_id or plan.get("status") != "active":
                raise RuntimeError("Selected launch mission is no longer active")
            steps = InitiativeRepository().steps_for([args.initiative_id]).get(args.initiative_id, [])
            if any(s.get("status") == "blocked" for s in steps):
                raise RuntimeError("Preparation is blocked; automatic delivery was not started")
            receipts = db.table("department_signals").select("id,outcome,payload,created_at").eq(
                "company_id", args.company_id).eq("initiative_id", args.initiative_id).eq(
                "kind", "INITIATIVE_STEP_RESULT").execute().data or []
            done_ids = {str((r.get("payload") or {}).get("step", {}).get("id"))
                        for r in receipts if r.get("outcome") == "reported"
                        and (r.get("payload") or {}).get("result", {}).get("status") == "done"}
            if steps and all(s.get("status") == "done" and str(s["id"]) in done_ids for s in steps):
                marketing_ids = {str(s["id"]) for s in steps if s.get("owner") == "Marketing"}
                latest_work = {}
                for receipt in sorted(receipts, key=lambda r: str(r.get("created_at") or "")):
                    step_id = str((receipt.get("payload") or {}).get("step", {}).get("id"))
                    if (receipt.get("outcome") == "reported" and step_id in marketing_ids
                            and (receipt.get("payload") or {}).get("result", {}).get("status") == "done"):
                        latest_work[step_id] = receipt
                work = list(latest_work.values())
                from app.services.analytics.research_deliverable_service import ResearchDeliverableService
                readable, seen = [], set()
                for receipt in work:
                    for item in (receipt.get("payload") or {}).get("result", {}).get("team", {}).get("files") or []:
                        rid = item.get("report_id")
                        if not rid or rid in seen or len(seen) >= 4:
                            continue
                        seen.add(rid)
                        artifact = ResearchDeliverableService().read(args.company_id, str(rid))
                        if artifact and artifact.get("content"):
                            readable.append(str(artifact["content"]))
                copy = "\n\n".join(readable).strip()
                if not copy:
                    copy = "\n\n".join(str((r.get("payload") or {}).get("result", {}).get(
                        "team", {}).get("sections") or "") for r in work).strip()
                copy = copy[:50000]
                if len(copy) < 400:
                    raise RuntimeError("Readable Marketing launch copy is missing; no email started")
                brief = directory / f"actual-launch-copy-{args.run_id}.txt"
                brief.write_text(copy, encoding="utf-8")
                report.update(phase="sending", ready_at=datetime.now(timezone.utc).isoformat(),
                              source_receipts=[r["id"] for r in work], brief_file=str(brief))
                save()
                sales_path = directory / f"sales-{args.run_id}.json"
                if not sales_path.exists():
                    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "live_launch_sales_email.py"),
                        "--company-id", args.company_id, "--self-test-email", args.self_test_email,
                        "--run-id", args.run_id, "--brief-file", str(brief), "--check-repeat",
                        "--direct-owner-tool"], cwd=ROOT)
                    report["sales_exit_code"] = result.returncode
                sales = json.loads(sales_path.read_text(encoding="utf-8")) if sales_path.exists() else {}
                report.update(sales_report=str(sales_path), email_verified=bool(sales.get("passed")),
                              inbox_message_id=sales.get("inbox_message_id"))
                if not sales.get("passed"):
                    raise RuntimeError(sales.get("error") or "Email test did not fully verify delivery and cleanup")
                message_id = str(uuid5(NAMESPACE_URL, f"launch-owner-delivery:{args.company_id}:{args.run_id}"))
                subject = sales.get("expected_subject") or "Launch demo"
                body = (f"**Launch rehearsal: owner email delivery verified**\n\n"
                        f"Sales used the completed Marketing copy and sent one internal demo email to "
                        f"{args.self_test_email}.\n\nSubject: {subject}\n"
                        f"Gmail inbox receipt: `{sales['inbox_message_id']}`.\n\n"
                        "The repeat attempt was suppressed, and the internal lead was stopped. "
                        "This confirms delivery to the owner; customer sales or demo bookings are not claimed.")
                db.table("chat_messages").upsert({"id": message_id, "session_id": args.session_id,
                    "role": "assistant", "content": body,
                    "metadata": {"unprompted": True, "source": "launch_owner_delivery_test",
                                 "initiative_id": args.initiative_id, "run_id": args.run_id,
                                 "inbox_message_id": sales["inbox_message_id"]}},
                    on_conflict="id", ignore_duplicates=True).execute()
                message = db.table("chat_messages").select("id,role,metadata").eq("id", message_id).eq(
                    "session_id", args.session_id).execute().data or []
                if not message:
                    raise RuntimeError("Email was delivered; same-chat report was not acknowledged")
                report.update(passed=True, phase="complete", chat_message_id=message_id)
                break
            report.update(phase="waiting_for_reported_mission", steps=[{
                "id": s["id"], "status": s.get("status")} for s in steps])
            save()
            time.sleep(15)
        if not report["passed"] and not report.get("error"):
            report["error"] = "Mission-to-email rehearsal deadline reached"
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        save()
    print(json.dumps({"passed": report["passed"], "error": report.get("error"), "report": str(path)}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
