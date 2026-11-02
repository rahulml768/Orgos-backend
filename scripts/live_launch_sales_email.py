"""Send one owner-only launch demo through the installed Sales department.

Uses the real DepartmentLoop._play, Jordan, Casey, model, database and Gmail.
Requires existing Sales direct-delivery authorization and never changes its policy.
This is an internal delivery demonstration, not evidence of customer acquisition.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
from email.utils import getaddresses
import json
import os
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

READ_ACTIONS = frozenset({
    "email.find", "email.get", "email.get_thread", "email.list_threads",
    "gmail-list-messages", "gmail-get-message", "gmail-list-threads",
    "gmail-get-thread", "gmail-get-profile", "gmail_find_email", "gmail_fetch_emails",
})
SEND_ACTIONS = frozenset({"gmail-send-email", "email.send"})


def safe(value):
    """Keep evidence useful while removing credentials from saved/printed data."""
    if isinstance(value, dict):
        return {str(k): "[REDACTED]" if re.search(
            r"token|secret|password|authorization|api[_-]?key|credential", str(k), re.I
        ) else safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [safe(v) for v in value]
    if isinstance(value, str):
        value = re.sub(r"(?i)\bBearer\s+[^\s\"']+", "Bearer [REDACTED]", value)
        for key, secret in os.environ.items():
            if (len(secret) >= 12 and re.search(
                    r"TOKEN|SECRET|PASSWORD|API_KEY|SERVICE_ROLE_KEY|PRIVATE_KEY", key, re.I)):
                value = value.replace(secret, "[REDACTED]")
        return value
    return value


def read_brief(path: Path) -> tuple[str, object]:
    raw = path.read_text(encoding="utf-8-sig").strip()
    if not raw:
        raise ValueError("Launch brief must contain the actual generated launch copy")
    if len(raw) > 60000:
        raise ValueError("Launch brief exceeds 60,000 characters; supply the actual copy excerpt")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw, raw
    if isinstance(parsed, str):
        return parsed, parsed
    # A structured launch report is also accepted. Preserve it in the audit artifact;
    # the original brief is handed to the specialist so no guessed copy is substituted.
    return json.dumps(parsed, ensure_ascii=False, indent=2), parsed


def recipient_addresses(value) -> list[str]:
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, list) and all(isinstance(item, str) for item in value):
        items = value
    else:
        return []
    return [address.strip().lower() for _, address in getaddresses(items) if address.strip()]


def saved_invitation_body(brief: str) -> str:
    match = re.search(r"^## Demo invitation email\s*$", brief, re.M)
    if not match:
        raise ValueError("Saved Marketing copy must include its demo invitation email section")
    section = re.split(r"^#{1,2}\s+", brief[match.end():], maxsplit=1, flags=re.M)[0].strip()
    if not re.match(r"^Subject:[^\n]+\n", section):
        raise ValueError("Saved demo invitation subject is missing")
    body = re.sub(r"^Subject:[^\n]+\n", "", section, count=1).strip()
    if len(body) < 200:
        raise ValueError("Saved demo invitation body is incomplete")
    return body


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", required=True)
    parser.add_argument("--self-test-email", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--brief-file", required=True, type=Path)
    parser.add_argument("--check-repeat", action="store_true",
                        help="Assert one immediate repeat is suppressed without sending")
    parser.add_argument("--direct-owner-tool", action="store_true",
                        help="Invoke installed Casey's send tool on the verified owner fixture and saved copy, without fresh prospect research")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", args.run_id):
        parser.error("run-id must use 1-80 letters, digits, underscores or hyphens")
    cid, email, tag = args.company_id, args.self_test_email.strip().lower(), args.run_id
    if (recipient_addresses(email) != [email] or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email)
            or any(c in email for c in "\r\n,;<>")):
        parser.error("self-test-email must be one plain email address")
    path = ROOT / "storage" / "launch-live-tests" / f"sales-{tag}.json"
    if path.exists():
        parser.error("This run already has an audit report; inspect it instead of repeating delivery")
    report = {
        "run_id": tag, "company_id": cid, "recipient": email, "passed": False,
        "started_at": datetime.now(timezone.utc).isoformat(), "trace": [],
        "scope": "Real installed Sales department, live model/database, one owner-only Gmail email",
        "limitation": "Internal owner email proves delivery, not prospect replies, sales or acquisition.",
        "brief_file": str(args.brief_file.resolve()), "policy_changed": False,
        "llm_provider": os.environ.get("LLM_PROVIDER", "configured default"),
        "cleanup": {"archived_fixture": False, "restored_previous": [], "errors": []},
    }
    path.parent.mkdir(parents=True, exist_ok=True)

    def save():
        path.write_text(json.dumps(safe(report), ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    save()
    lead, released_previous, patched = None, [], False
    fixture_insert_attempted, label = False, None
    db = None
    verification_passed = False
    original_execute = original_action = original_research = original_send = None
    try:
        brief, brief_source = read_brief(args.brief_file)
        prepared_body = saved_invitation_body(brief) if args.direct_owner_tool else None
        report["launch_copy"] = brief_source
        save()
        from app.db.client import supabase as db
        from app.agents.base import EmployeeAgent
        from app.agents.sales.sdr import SalesDevelopmentRep
        from app.agents.sales.outreach_specialist import OutreachSpecialist
        from app.repositories.agent_repository import AgentRepository
        from app.repositories.company_repository import CompanyRepository
        from app.repositories.department_repository import DepartmentRepository
        from app.repositories.integration_repository import IntegrationRepository
        from app.repositories.user_repository import UserRepository
        from app.services.departments.charters import SALES
        from app.services.departments.loop import DepartmentLoop
        from app.services.departments.watchers import lead_facts
        from app.services.integrations.integration_action_service import IntegrationActionService
        from app.services.outreach.sales_delivery_service import SalesDeliveryService

        company = CompanyRepository().get_by_id(cid)
        if not company:
            raise ValueError("Workspace does not exist")
        owner = UserRepository().get_by_user_id(company.get("owner_id") or "") or {}
        if str(owner.get("email") or "").strip().lower() != email:
            raise ValueError("Recipient must be the saved workspace owner")
        policy = (company.get("guardrails") or {}).get("sales_delivery") or {}
        if policy.get("enabled") is not True:
            raise ValueError("Existing Sales direct-delivery policy is not enabled")
        if str(policy.get("sender_email") or "").strip().lower() != email:
            raise ValueError("Existing Sales sender must be the connected owner Gmail")
        account = IntegrationRepository().find_by_address(cid, "gmail", email)
        if not account or account.get("status") != "connected":
            raise ValueError("The authorized owner Gmail is not connected")
        if not account.get("account_ref"):
            primary = IntegrationRepository().get_by_company_and_provider(cid, "gmail")
            if not primary or primary.get("id") != account.get("id"):
                raise ValueError("Legacy sender is no longer the selected primary Gmail")
        depts = DepartmentRepository().get_by_company(cid) or []
        matches = [d for d in depts if d.get("name") == "Sales"]
        if len(matches) != 1:
            raise ValueError("Expected exactly one installed Sales department")
        dept = matches[0]
        team = {node.get("role"): node for node in AgentRepository().get_by_department(dept["id"]) or []}
        required = (SALES.research_role, SALES.outreach_role)
        if any(role not in team for role in required):
            raise ValueError("Both installed Sales researcher and outreach specialist are required")
        report["makers"] = [{"id": team[role]["id"], "name": team[role].get("name"), "role": role}
                             for role in required]
        report["policy"] = {k: policy.get(k) for k in ("enabled", "sender_email", "max_daily_emails")}
        report["sender_integration_id"] = account.get("id")

        previous = (db.table("leads").select("id,email,source_detail,status,do_not_contact")
                    .eq("company_id", cid).eq("email", email).execute().data or [])
        # Customer rows and active fixtures are never altered to make room for a test.
        if any(row.get("do_not_contact") is not True or
               "self-test:" not in str(row.get("source_detail") or "").lower() for row in previous):
            raise ValueError("Owner address has an active/customer lead; preserve it and abort this test")
        label = f"sales-direct-self-test:launch-{tag}"
        if (db.table("leads").select("id").eq("company_id", cid)
                .eq("source_detail", label).execute().data):
            raise ValueError("A fixture already exists for this run; inspect its receipts")
        report["previous_stopped_fixtures"] = previous
        report["preflight_passed"] = True
        save()

        subject = f"{company.get('name') or 'Product'} launch demo {tag}"
        report["expected_subject"] = subject
        original_execute, original_action = EmployeeAgent._execute, IntegrationActionService.execute
        original_research, original_send = SalesDevelopmentRep._research_prospect, OutreachSpecialist._send_outreach_email

        def traced_call(agent, tool, arguments, callback):
            row = {"agent": agent.node.get("name"), "agent_id": agent.node.get("id"),
                   "role": agent.node.get("role"), "tool": tool, "arguments": safe(arguments)}
            report["trace"].append(row)
            save()
            try:
                result = callback()
                row["result"] = safe(result[0] if isinstance(result, tuple) else result)
                if tool == "send_outreach_email":
                    row["claim_check"] = safe(getattr(agent, "_last_product_claim_check", None))
                return result
            except Exception as exc:
                row["error"] = safe(f"{type(exc).__name__}: {exc}")
                raise
            finally:
                save()

        def traced_execute(agent, name, arguments, delegations):
            return traced_call(agent, name, arguments,
                               lambda: original_execute(agent, name, arguments, delegations))

        def traced_research(agent, arguments):
            return traced_call(agent, "research_prospect", arguments,
                               lambda: original_research(agent, arguments))

        def scoped_send(agent, arguments, **kwargs):
            if agent.company_id != cid:
                raise ValueError("Launch demo specialist belongs to a different workspace")
            if not lead or str(arguments.get("lead_id") or "") != str(lead["id"]):
                raise ValueError("Launch demo only permits its labelled internal lead")
            if recipient_addresses(arguments.get("to")) != [email]:
                raise ValueError("Launch demo only permits the authorized owner recipient")
            return traced_call(agent, "send_outreach_email", arguments,
                               lambda: original_send(agent, arguments, **kwargs))

        async def owner_only(action_service, company_id, provider, action_name, props, **kwargs):
            normalized = str(action_name).lower()
            if company_id != cid or str(provider).lower() != "gmail":
                raise ValueError("Launch demo integrations are scoped to this workspace Gmail")
            if normalized in SEND_ACTIONS:
                to = props.get("to") or props.get("recipient_email")
                if recipient_addresses(to) != [email]:
                    raise ValueError("Outbound Gmail is limited to the exact authorized owner")
                extras = ("cc", "bcc", "ccRecipients", "bccRecipients", "cc_recipients", "bcc_recipients")
                if any(props.get(key) for key in extras):
                    raise ValueError("Launch demo cannot add any CC or BCC recipients")
                if props.get("subject") != subject:
                    raise ValueError("Launch demo requires its exact unique email subject")
                if kwargs.get("account_ref") != account.get("account_ref"):
                    raise ValueError("Launch demo must use the verified owner Gmail account")
                if report.get("provider_send_attempts", 0):
                    raise ValueError("One provider send was already attempted; reconcile before another")
                report["provider_send_attempts"] = 1
                report["provider_send"] = {"provider": provider, "action": action_name,
                    "to": email, "subject": props.get("subject"), "body": props.get("body")}
                save()
                result = await original_action(action_service, company_id, provider, action_name, props, **kwargs)
                report["provider_send"]["result"] = safe(result)
                save()
                return result
            if normalized not in READ_ACTIONS:
                raise ValueError("Integration action is outside this owner-only launch demo")
            return await original_action(action_service, company_id, provider, action_name, props, **kwargs)

        EmployeeAgent._execute, IntegrationActionService.execute = traced_execute, owner_only
        SalesDevelopmentRep._research_prospect, OutreachSpecialist._send_outreach_email = traced_research, scoped_send
        patched = True
        for row in previous:
            # Track the release before the request: a lost database response may still
            # have committed, in which case finally must restore the old fixture.
            released_previous.append(row)
            released = (db.table("leads").update({"email": None}).eq("id", row["id"])
                        .eq("company_id", cid).eq("email", email).eq("do_not_contact", True)
                        .execute().data or [])
            if len(released) != 1:
                raise RuntimeError("Stopped prior fixture changed during preflight; abort")
        fixture_insert_attempted = True
        inserted = (db.table("leads").insert({
            "company_id": cid, "email": email,
            "name": " ".join(filter(None, [owner.get("first_name"), owner.get("last_name")])) or "Workspace owner",
            "company_name": f"{company.get('name') or 'Workspace'} internal launch delivery demo",
            "source": "manual", "source_detail": label, "status": "researched",
            "email_verified": True, "do_not_contact": False,
            "notes": f"Owner-authorized internal launch email demo {tag}; not a prospect. "
                     f"Exact subject: {subject}. Use saved launch copy in the director's brief."
        }).execute().data or [])
        if len(inserted) != 1:
            raise RuntimeError("Could not confirm creation of one internal fixture")
        lead = inserted[0]
        report["lead_id"] = lead["id"]
        save()
        print("Running installed Sales for one owner launch demo...", flush=True)
        if args.direct_owner_tool:
            from app.agents.registry import agent_for
            casey = agent_for(cid, team[SALES.outreach_role])
            body = f"This is your authorized internal launch/product demo test ({tag}); it is not customer outreach.\n\n" + prepared_body
            sent_result, sent_action = casey._send_outreach_email({"lead_id": lead["id"],
                "to": email, "subject": subject, "body": body})
            report["makers"] = [m for m in report["makers"] if m["role"] == SALES.outreach_role]
            report["scope"] = "Actual installed Casey send tool, verified owner fixture and real saved Marketing copy; live model claim check/database/Gmail, no prospect-research claim"
            report["play"] = {"status": "done" if sent_result.get("success") else "blocked",
                              "result": sent_result, "action": sent_action}
        else:
            report["play"] = DepartmentLoop()._play(
                company, dept, SALES, [lead_facts(lead, datetime.now(timezone.utc))], [lead["id"]],
            f"Owner authorized one INTERNAL launch demo email, run {tag}. Recipient is the owner, "
            f"not a prospect. Use exact subject '{subject}'. Explain the product demo and upcoming "
            "launch using the actual launch copy below. Do not invent prices, discounts, launch "
            "dates, conversion results, demo links or attachments. Clearly label the message as "
            "an internal demo. Use ONLY the current company profile for product claims; "
            "do not repeat draft claims about 19 connected tools, universal Slack/WhatsApp "
            "approvals, guaranteed automation or any demo duration. CTA must be exactly "
            "https://agentra.live. Use the known owner name in the greeting and signature; "
            "no name placeholders.\n\nACTUAL GENERATED LAUNCH COPY:\n" + brief,
            "send one short, clear internal launch/product demo email using the supplied actual copy",
            email="internal launch demo email")
        save()
        sent = (db.table("messages").select("id,subject,body,sent_at,provider,provider_message_id,conversation_id")
                .eq("company_id", cid).eq("lead_id", lead["id"]).eq("direction", "outbound")
                .not_.is_("sent_at", "null").execute().data or [])
        report["outbound_messages"] = sent
        events = (db.table("sales_events").select("id,provider,provider_event_id,status,payload,processed_at")
                  .eq("company_id", cid).eq("lead_id", lead["id"]).eq("provider", "sales_direct")
                  .execute().data or [])
        report["delivery_events"] = events
        save()
        if len(sent) != 1 or report["play"].get("status") != "done" or sent[0]["subject"] != subject:
            raise RuntimeError("Department play did not produce exactly one delivered, uniquely labelled email")
        if len(events) != 1 or (events[0].get("payload") or {}).get("execution_result", {}).get("status") != "sent":
            raise RuntimeError("One durable successful Sales provider event was not confirmed")
        result = (report.get("provider_send") or {}).get("result") or {}
        if report.get("provider_send_attempts") != 1 or not result.get("success"):
            raise RuntimeError("One actual successful owner Gmail provider send was not confirmed")
        receipt = None
        action = IntegrationActionService()
        for attempt in range(10):
            found = asyncio.run(action.execute(cid, "gmail", "email.find",
                {"query": f'in:inbox subject:"{subject}"', "max_results": 10},
                account_ref=account.get("account_ref")))
            messages = (found.get("data") or {}).get("messages") or []
            if found.get("success") and messages:
                receipt = messages[0]
                break
            if attempt < 9:
                time.sleep(2)
        report["inbox_receipt"] = safe(receipt)
        report["inbox_message_id"] = (receipt or {}).get("messageId") or (receipt or {}).get("id")
        if not report["inbox_message_id"]:
            raise RuntimeError("Uniquely labelled owner Gmail inbox receipt was not found")
        if args.check_repeat:
            repeat = SalesDeliveryService(cid).send({"lead_id": lead["id"], "to": email,
                "subject": subject, "body": "Duplicate assertion only; this body must never be sent."})
            report["repeat_outcome"] = repeat
            if repeat.get("status") != "already_contacted":
                raise RuntimeError("Immediate repeat did not return already_contacted suppression")
            after = (db.table("messages").select("id").eq("company_id", cid).eq("lead_id", lead["id"])
                     .eq("direction", "outbound").not_.is_("sent_at", "null").execute().data or [])
            if len(after) != 1 or report.get("provider_send_attempts") != 1:
                raise RuntimeError("Repeat assertion altered single-message delivery evidence")
        report["pending_approvals"] = len(db.table("approvals").select("id").eq("company_id", cid)
            .eq("status", "pending").contains("payload", {"lead_id": lead["id"]}).execute().data or [])
        if report["pending_approvals"]:
            raise RuntimeError("Internal demo unexpectedly created pending approvals")
        verification_passed = True
    except Exception as exc:
        report["error"] = safe(f"{type(exc).__name__}: {exc}")
    finally:
        if patched:
            EmployeeAgent._execute, IntegrationActionService.execute = original_execute, original_action
            SalesDevelopmentRep._research_prospect, OutreachSpecialist._send_outreach_email = original_research, original_send
        if fixture_insert_attempted and not lead and db is not None:
            try:
                # An insert can commit even if its response is lost. Recover only the
                # unique labelled row this run preflighted as absent, then stop it.
                recovered = (db.table("leads").select("*").eq("company_id", cid)
                             .eq("source_detail", label).execute().data or [])
                if len(recovered) > 1:
                    raise RuntimeError("More than one fixture found for the unique run label")
                if recovered:
                    lead = recovered[0]
                    report["lead_id"] = lead["id"]
            except Exception as exc:
                report["cleanup"]["errors"].append(safe(f"Fixture recovery: {type(exc).__name__}: {exc}"))
        if lead and db is not None:
            try:
                archived = (db.table("leads").update({"email": None, "do_not_contact": True,
                    "status": "disqualified", "notes": f"Internal launch self-test {tag} complete. "
                    f"Original self-test address: {email}. Never contact as a customer."})
                    .eq("id", lead["id"]).eq("company_id", cid).execute().data or [])
                if len(archived) != 1 or archived[0].get("email") is not None or archived[0].get("do_not_contact") is not True:
                    raise RuntimeError("Fixture archive was not confirmed")
                db.table("conversations").update({"status": "closed"}).eq("lead_id", lead["id"]).eq("company_id", cid).execute()
                report["cleanup"]["archived_fixture"] = True
                report["final_lead"] = {k: archived[0].get(k) for k in ("id", "email", "status", "do_not_contact")}
            except Exception as exc:
                report["cleanup"]["errors"].append(safe(f"Fixture cleanup: {type(exc).__name__}: {exc}"))
        for row in released_previous:
            try:
                # Only restore a still-stopped fixture whose address is still null;
                # never overwrite an address changed by another process.
                db.table("leads").update({"email": row["email"]}).eq("id", row["id"]) \
                    .eq("company_id", cid).eq("do_not_contact", True).is_("email", "null").execute()
                restored = (db.table("leads").select("id,email,do_not_contact").eq("id", row["id"])
                            .eq("company_id", cid).execute().data or [])
                if (len(restored) != 1 or restored[0].get("email") != row["email"]
                        or restored[0].get("do_not_contact") is not True):
                    raise RuntimeError("Prior stopped fixture address restoration was not confirmed")
                report["cleanup"]["restored_previous"].append(row["id"])
            except Exception as exc:
                report["cleanup"]["errors"].append(safe(f"Prior fixture restore: {type(exc).__name__}: {exc}"))
        report["passed"] = bool(verification_passed and report["cleanup"]["archived_fixture"]
                                and not report["cleanup"]["errors"])
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        save()
    print(json.dumps(safe({k: report.get(k) for k in (
        "run_id", "passed", "error", "lead_id", "makers", "inbox_message_id", "pending_approvals", "cleanup"
    )}), ensure_ascii=False, default=str))
    print(f"Report: {path}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
