"""Explicitly enable inbound Sales and send one labelled owner-mailbox smoke test.

Uses the real installed Casey, enrollment RPC, worker, database and Gmail connector.
Run only with an authorized connected self-test address; never accepts another recipient.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", required=True)
    parser.add_argument("--self-test-email", required=True)
    parser.add_argument("--buyer-segment", required=True)
    parser.add_argument("--enable", action="store_true", required=True)
    args = parser.parse_args()
    from app.db.client import supabase as db
    from app.repositories.agent_repository import AgentRepository
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.integration_repository import IntegrationRepository
    from app.repositories.lead_repository import LeadRepository
    from app.agents.registry import agent_for
    from app.services.integrations.integration_action_service import IntegrationActionService
    from app.services.outreach.sales_automation_service import SalesAutomationService

    cid, email = args.company_id, args.self_test_email.strip().lower()
    account = IntegrationRepository().find_by_address(cid, "gmail", email)
    if not account or account.get("status") != "connected":
        raise ValueError("Self-test must use a connected Gmail account")
    existing = db.table("leads").select("id,source_detail,do_not_contact").eq("company_id", cid).eq("email", email).execute().data
    if existing and not (str(existing[0].get("source_detail") or "").startswith("sales-runtime-self-test:")
                         and existing[0].get("do_not_contact")):
        raise ValueError("Address already belongs to a lead; preserve it and review the earlier test")
    if existing and db.table("sales_enrollments").select("id").eq("company_id", cid).eq("lead_id", existing[0]['id']).execute().data:
        raise ValueError("A self-test enrollment already exists; check its receipt instead of sending again")
    company_repo = CompanyRepository()
    company = company_repo.get_by_id(cid)
    target = f"Sales target buyers (confirmed by owner): {args.buyer_segment.strip()}."
    description = company.get("description") or ""
    if target not in description:
        company_repo.update(cid, {"description": description.rstrip() + "\n\n" + target})
    nodes = AgentRepository().get_all_by_company(cid)
    node = next(n for n in nodes if n.get("role") == "outreach_specialist")
    casey = agent_for(cid, node)
    # These exact saved steps are the owner's enabled inbound campaign. Cold
    # researched accounts keep their individual approval gate.
    steps = [{"delay_days": 0, "subject": "Your enquiry about Zavorik",
              "body": "Hi {first_name},\n\nThanks for reaching out about Zavorik. Alex coordinates AI employees for Marketing and Sales. Which sales or marketing task would you like your team to handle first?\n\nRahul\nZavorik\n\nReply 'stop' if you do not want further email."}]
    result, _ = casey._execute_extra("configure_sales_automation", {
        "enabled": True, "provider": "gmail", "sender_email": email,
        "sources": ["form"], "include_qualified": False, "steps": steps})
    if not result.get("success"):
        raise RuntimeError(result.get("error") or "Could not enable inbound Sales")
    run_id = uuid.uuid4().hex[:12]
    subject = f"Zavorik Sales self-test {run_id}"
    test_steps = [{"delay_days": 0, "subject": subject,
                   "body": f"Rahul, this is your authorized Sales runtime self-test ({run_id}).\n\nIt checks the real lead capture, durable enrollment, Casey's configured Gmail sender, email delivery and saved conversation. This is an internal test, not a customer offer.\n\nZavorik Sales"}]
    report = {"company_id": cid, "run_id": run_id, "subject": subject,
              "sender": email, "recipient": email, "buyer_segment": args.buyer_segment,
              "automation_enabled": True, "automatic_sources": ["form"],
              "qualified_cold_leads_auto_send": False, "passed": False,
              "started_at": datetime.now(timezone.utc).isoformat()}
    path = ROOT / "storage" / "sales-live-tests" / "production-delivery.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    def save():
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    save()
    lead = None
    try:
        repo = LeadRepository()
        lead = repo.capture(cid, {"email": email, "name": "Rahul - internal self-test",
            "company_name": "Zavorik internal runtime test", "source": "form",
            "source_detail": f"sales-runtime-self-test:{run_id}",
            "message": "Owner authorized delivery test only; not a real sales prospect."})
        if not lead:
            raise RuntimeError("Self-test lead was not captured")
        if existing:
            # Only an explicitly labelled and stopped self-test may be reactivated.
            # PostgreSQL's timestamp keyword keeps capture and activation on its clock.
            lead = repo.update(lead['id'], cid, {"captured_at": "now", "status": "new",
                "do_not_contact": False, "email_verified": None})
        report["lead_id"] = lead["id"]
        db.rpc("queue_sales_enrollments", {}).execute()
        jobs = db.table("sales_enrollments").select("*").eq("company_id", cid).eq("lead_id", lead["id"]).execute().data
        if len(jobs or []) != 1:
            raise RuntimeError("Expected one durable self-test enrollment")
        job = jobs[0]
        if job["status"] != "pending":
            raise RuntimeError("Worker already claimed enrollment; check mailbox before rerunning")
        # Replace only this labelled test job's snapshot, not the live campaign.
        settings = {**job["settings"], "steps": test_steps}
        job = db.table("sales_enrollments").update({"settings": settings}).eq("id", job["id"]).eq("company_id", cid).eq("status", "pending").execute().data[0]
        report["enrollment_id"] = job["id"]
        save()
        report["worker_outcome"] = asyncio.run(SalesAutomationService()._enroll(job))
        save()
        # A request accepted by the connector is not the assertion: read back the
        # uniquely labelled message from the receiving mailbox and stored records.
        action = IntegrationActionService()
        receipt = None
        for attempt in range(6):
            found = asyncio.run(action.execute(cid, "gmail", "email.find", {
                "query": f'in:inbox subject:"{subject}"', "max_results": 5},
                account_ref=account.get("account_ref")))
            data = found.get("data") or {}
            messages = data.get("messages") if isinstance(data, dict) else None
            if found.get("success") and messages:
                receipt = messages[0]
                break
            if report["worker_outcome"] != "sent":
                break
            time.sleep(2)
        report["inbox_received"] = bool(receipt)
        report["mailbox_message_id"] = (receipt or {}).get("messageId") or (receipt or {}).get("id")
        row = db.table("sales_enrollments").select("status,step_index,first_sent_at,last_error").eq("id", job["id"]).eq("company_id", cid).execute().data[0]
        report["enrollment"] = row
        messages = db.table("messages").select("id,sent_at,direction").eq("company_id", cid).eq("lead_id", lead["id"]).execute().data or []
        report["stored_sent_messages"] = sum(m["direction"] == "outbound" and bool(m.get("sent_at")) for m in messages)
        report["passed"] = (report["worker_outcome"] == "sent" and report["inbox_received"]
                            and row["status"] == "completed" and bool(row["first_sent_at"])
                            and report["stored_sent_messages"] == 1)
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        # Keep the labelled audit evidence, remove the owner from future outreach.
        if lead:
            LeadRepository().mark_do_not_contact(lead["id"], cid, reason="Internal self-test complete; never contact as prospect")
            LeadRepository().advance_stage(lead["id"], cid, "disqualified", by="runtime_self_test", note="Internal test record, not a sales opportunity")
        save()
    print(json.dumps(report, ensure_ascii=False, default=str))
    return not report["passed"]


if __name__ == "__main__":
    raise SystemExit(main())
