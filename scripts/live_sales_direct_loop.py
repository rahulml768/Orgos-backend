"""Authorized owner-only Gmail round trip through the installed Sales employees.

Runs local application code against live models, database and Gmail. It is not an
authenticated HTTP chat test. Internal fixtures are stopped and retain their receipts.
"""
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
    parser.add_argument("--enable", action="store_true", required=True)
    args = parser.parse_args()
    from app.db.client import supabase as db
    from app.repositories.company_repository import CompanyRepository
    from app.repositories.department_repository import DepartmentRepository
    from app.repositories.integration_repository import IntegrationRepository
    from app.repositories.lead_repository import LeadRepository
    from app.services.departments.charters import SALES
    from app.services.departments.loop import DepartmentLoop
    from app.services.departments.watchers import lead_facts
    from app.services.departments.lead_replies import LeadReplies
    from app.services.integrations.integration_action_service import IntegrationActionService
    from app.services.outreach.sales_delivery_service import SalesDeliveryService
    from app.agents.base import EmployeeAgent

    cid, email = args.company_id, args.self_test_email.strip().lower()
    account = IntegrationRepository().find_by_address(cid, "gmail", email)
    if not account or account.get("status") != "connected":
        raise ValueError("Self-test must use the connected owner Gmail")
    company = CompanyRepository().get_by_id(cid)
    from app.repositories.user_repository import UserRepository
    owner = UserRepository().get_by_user_id(company["owner_id"]) or {}
    if str(owner.get("email") or "").lower() != email:
        raise ValueError("Recipient must be the workspace owner")
    dept = next(d for d in DepartmentRepository().get_by_company(cid) if d["name"] == "Sales")
    policy = {"enabled": True, "sender_email": email, "max_daily_emails": 10}
    company = CompanyRepository().update(cid, {"guardrails": {**(company.get("guardrails") or {}),
                                         "sales_delivery": policy}})
    tag = uuid.uuid4().hex[:10]
    report = {"run_id": tag, "company_id": cid, "policy": policy, "trace": [], "passed": False,
              "scope": "Local Sales code with real production database, model and authorized owner Gmail"}
    path = ROOT / "storage" / "sales-live-tests" / f"direct-loop-{tag}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    def save():
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    original_execute, original_action = EmployeeAgent._execute, IntegrationActionService.execute
    def traced(self, name, arguments, delegations):
        row = {"agent": self.node.get("name"), "tool": name}
        report["trace"].append(row)
        save()
        result = original_execute(self, name, arguments, delegations)
        if name == "send_outreach_email":
            row["claim_check"] = getattr(self, "_last_product_claim_check", None)
        row["result"] = result[0] if isinstance(result, tuple) else result
        save()
        return result
    async def owner_only(self, company_id, provider, action, props, **kwargs):
        if action in ("gmail-send-email", "email.reply_to_thread", "email.send"):
            recipient = props.get("to") or props.get("recipient_email")
            if company_id != cid or str(recipient).lower() != email:
                raise ValueError("This real test allows only the authorized self-test recipient")
        return await original_action(self, company_id, provider, action, props, **kwargs)
    EmployeeAgent._execute, IntegrationActionService.execute = traced, owner_only
    action = IntegrationActionService()
    def received(subject):
        for _ in range(8):
            found = asyncio.run(action.execute(cid, "gmail", "email.find",
                {"query": f'in:inbox subject:"{subject}"', "max_results": 10}, account_ref=account.get("account_ref")))
            messages = (found.get("data") or {}).get("messages") or []
            if found.get("success") and messages:
                return messages[0]
            time.sleep(2)
        raise RuntimeError("Gmail inbox receipt not found")

    previous, lead = [], None
    try:
        previous = db.table("leads").select("id,source_detail,do_not_contact,email").eq("company_id", cid).eq("email", email).execute().data or []
        if any(not r.get("do_not_contact") or "self-test:" not in str(r.get("source_detail") or "") for r in previous):
            raise ValueError("Preserve an existing customer lead; only stopped internal test fixtures may be reused")
        # The address index permits one row. Temporarily release stopped test fixtures;
        # restore them after the new fixture is stopped and its address is archived.
        for row in previous:
            db.table("leads").update({"email": None}).eq("id", row["id"]).eq("company_id", cid).execute()
        subject = f"Zavorik direct Sales self-test {tag}"
        lead = db.table("leads").insert({"company_id": cid, "email": email,
            "name": "Rahul", "company_name": "Zavorik internal Sales delivery test",
            "source": "manual", "source_detail": f"sales-direct-self-test:{tag}",
            "status": "researched", "email_verified": True,
            "notes": f"Internal owner-authorized delivery test. Use subject '{subject}'. "
                     "Send a short internal test email, not a customer offer. Owner Gmail is the intended recipient."}).execute().data[0]
        report["lead_id"] = lead["id"]
        save()
        print("Running Jordan research and Casey direct delivery with real tools...", flush=True)
        play = DepartmentLoop()._play(company, dept, SALES, [lead_facts(lead, datetime.now(timezone.utc))],
            [lead["id"]], f"Run the owner-authorized internal Gmail delivery check {tag}. "
            f"Use exact subject '{subject}'. Do not pitch the owner as a customer.",
            "send a short internal delivery-test email", email="self-test email")
        report["play"] = play
        save()
        sent = db.table("messages").select("id,subject,body,sent_at").eq("company_id", cid).eq("lead_id", lead["id"]).eq("direction", "outbound").not_.is_("sent_at", "null").execute().data or []
        if len(sent) != 1 or play.get("status") != "done":
            raise RuntimeError("The department play did not produce exactly one delivered email")
        receipt = received(sent[0]["subject"])
        report["initial_inbox_receipt"] = receipt.get("messageId") or receipt.get("id")
        repeat = SalesDeliveryService(cid).send({"lead_id": lead["id"], "to": email,
            "subject": subject, "body": "Do not send this duplicate"})
        report["repeat_outcome"] = repeat
        if repeat.get("status") != "already_contacted":
            raise RuntimeError("Repeated play did not respect the follow-up cooldown")

        reply_subject = f"Sales loop answer check {tag}"
        reply_body = "Does Zavorik have AI employees for Marketing and Sales?"
        external = asyncio.run(action.execute(cid, "gmail", "gmail-send-email",
            {"to": email, "subject": reply_subject, "body": reply_body, "bodyType": "plain"},
            account_ref=account.get("account_ref")))
        if not external.get("success"):
            raise RuntimeError("Could not send the owner self-test question")
        reply_receipt = received(reply_subject)
        incoming_id = reply_receipt.get("messageId") or reply_receipt.get("id")
        if not incoming_id:
            raise RuntimeError("Real reply receipt has no message id")
        incoming = db.table("inbound_emails").insert({"company_id": cid,
            "message_id": "self-test:" + incoming_id, "subject": reply_subject,
            "original_from": email, "original_to": email, "to_address": email, "forwarded_by": email,
            "raw": {"TextBody": reply_body, "self_test": tag, "gmail_message_id": incoming_id},
            "reply_from": email, "reply_account_ref": account.get("account_ref") or "",
            "identity_status": "resolved", "status": "understood", "attention_by": "sales",
            "thread_id": reply_receipt.get("threadId") or reply_receipt.get("thread_id")}).execute().data[0]
        print("Processing real Gmail question through Sales reply decision and delivery...", flush=True)
        report["reply_outcome"] = LeadReplies().handle(cid, incoming, lead["id"], datetime.now(timezone.utc))
        reply_state = db.table("inbound_emails").select("draft_status,approval_id,draft_subject,draft_error").eq("id", incoming["id"]).eq("company_id", cid).execute().data[0]
        report["reply_state"] = reply_state
        if reply_state.get("draft_status") != "sent" or reply_state.get("approval_id"):
            raise RuntimeError("Sales reply was not delivered directly: " + str(reply_state))
        answer_receipt = received(reply_state["draft_subject"])
        report["answer_inbox_receipt"] = answer_receipt.get("messageId") or answer_receipt.get("id")

        opt_subject = f"Sales loop opt-out check {tag}"
        opt_body = "Stop emailing me. Remove me from your list."
        external = asyncio.run(action.execute(cid, "gmail", "gmail-send-email",
            {"to": email, "subject": opt_subject, "body": opt_body, "bodyType": "plain"}, account_ref=account.get("account_ref")))
        if not external.get("success"):
            raise RuntimeError("Could not send the owner opt-out test")
        opt_receipt = received(opt_subject)
        opt_id = opt_receipt.get("messageId") or opt_receipt.get("id")
        opt_row = db.table("inbound_emails").insert({"company_id": cid, "message_id": "self-test:" + opt_id,
            "subject": opt_subject, "original_from": email, "original_to": email, "forwarded_by": email,
            "raw": {"TextBody": opt_body, "self_test": tag, "gmail_message_id": opt_id},
            "reply_from": email, "reply_account_ref": account.get("account_ref") or "",
            "identity_status": "resolved", "status": "understood", "attention_by": "sales"}).execute().data[0]
        report["opt_out_outcome"] = LeadReplies().handle(cid, opt_row, lead["id"], datetime.now(timezone.utc))
        report["after_opt_out"] = SalesDeliveryService(cid).send({"lead_id": lead["id"], "to": email,
            "subject": "Must not send", "body": "Opt-out must prevent this"}, reply_id=str(uuid.uuid4()))
        persisted = db.table("leads").select("status,do_not_contact").eq("id", lead["id"]).eq("company_id", cid).execute().data[0]
        report["final_lead"] = persisted
        report["pending_approvals"] = len(db.table("approvals").select("id").eq("company_id", cid)
                                          .eq("status", "pending").contains("payload", {"lead_id": lead["id"]}).execute().data or [])
        report["passed"] = (bool(report["initial_inbox_receipt"]) and bool(report["answer_inbox_receipt"])
                            and persisted["do_not_contact"] and report["after_opt_out"]["status"] == "not_sent"
                            and report["pending_approvals"] == 0)
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        EmployeeAgent._execute, IntegrationActionService.execute = original_execute, original_action
        if lead:
            db.table("leads").update({"email": None, "do_not_contact": True, "status": "disqualified",
                "notes": f"Internal self-test {tag} complete. Original self-test address: {email}. Never contact as customer."}) \
                .eq("id", lead["id"]).eq("company_id", cid).execute()
            db.table("conversations").update({"status": "closed"}).eq("lead_id", lead["id"]).eq("company_id", cid).execute()
        for row in previous:
            db.table("leads").update({"email": email}).eq("id", row["id"]).eq("company_id", cid).execute()
        save()
    print(json.dumps({k: report.get(k) for k in ("run_id", "passed", "error", "initial_inbox_receipt", "answer_inbox_receipt", "final_lead", "pending_approvals")}, default=str))
    print(f"Report: {path}")
    return not report["passed"]


if __name__ == "__main__":
    raise SystemExit(main())
