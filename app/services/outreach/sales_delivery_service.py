"""Workspace-authorized Sales delivery, with a durable claim before sending.

Delivery attempts use the existing sales_events unique provider reference. They start
as 'sending', outside the webhook worker's pending queue. An ambiguous send is never
automatically replayed: the receipt remains visible for reconciliation with Sent mail.
"""
from datetime import datetime, timedelta, timezone


class SalesDeliveryService:
    def __init__(self, company_id):
        from app.db.client import supabase
        from app.repositories.company_repository import CompanyRepository
        self.company_id, self.db = company_id, supabase
        company = CompanyRepository().get_by_id(company_id) or {}
        self.policy = (company.get("guardrails") or {}).get("sales_delivery") or {}

    @property
    def enabled(self):
        return self.policy.get("enabled") is True

    def send(self, payload, *, reply_id=None, mark_inbound=True):
        from app.repositories.integration_repository import IntegrationRepository
        from app.services.workflow.approval_service import ApprovalService
        payload = {**payload, "company_id": self.company_id, "provider": "gmail"}
        if not self.enabled:
            return {"success": False, "status": "not_sent", "message": "Sales direct delivery is disabled."}
        lead, refusal = ApprovalService._outreach_lead(
            self.company_id, payload.get("lead_id"), payload.get("to") or "")
        if refusal or not lead:
            return {"success": False, "status": "not_sent", "message": refusal or "A saved lead is required."}
        payload["lead_id"] = lead["id"]
        sender = str(self.policy.get("sender_email") or "").strip()
        account = IntegrationRepository().find_by_address(self.company_id, "gmail", sender)
        if not account or account.get("status") != "connected":
            return {"success": False, "status": "not_sent", "message": "The configured Sales mailbox is disconnected."}
        if not account.get("account_ref"):
            primary = IntegrationRepository().get_by_company_and_provider(self.company_id, "gmail")
            if not primary or primary.get("id") != account.get("id"):
                return {"success": False, "status": "not_sent", "message": "The selected legacy mailbox is no longer primary."}
        if payload.get("reply_from") and payload["reply_from"].lower() != sender.lower():
            return {"success": False, "status": "not_sent", "message": "Reply belongs to a different mailbox."}
        payload.update(sender_email=sender, account_ref=account.get("account_ref"))
        now = datetime.now(timezone.utc)
        try:
            sent = (self.db.table("messages").select("id,sent_at")
                    .eq("company_id", self.company_id).eq("lead_id", lead["id"])
                    .eq("direction", "outbound").not_.is_("sent_at", "null")
                    .order("sent_at", desc=True).limit(1).execute().data or [])
            key = (f"reply:{lead['id']}:{reply_id}" if reply_id else
                   f"outreach:{lead['id']}:{sent[0]['id'] if sent else 'first'}")
            existing = (self.db.table("sales_events").select("*")
                        .eq("company_id", self.company_id).eq("provider", "sales_direct")
                        .eq("provider_event_id", key).limit(1).execute().data or [])
            if existing:
                result = (existing[0].get("payload") or {}).get("execution_result")
                return {**(result or {"status": "delivery_uncertain", "message":
                        "Delivery was already claimed. Check Sent mail before retrying."}),
                        "success": bool(result and result.get("status") == "sent"),
                        "duplicate": True, "delivery_id": existing[0]["id"]}
            if not reply_id:
                enrollment = (self.db.table("sales_enrollments").select("id")
                              .eq("company_id", self.company_id).eq("lead_id", lead["id"])
                              .in_("status", ["pending", "processing"]).limit(1).execute().data or [])
                if enrollment:
                    return {"success": False, "status": "not_sent", "message":
                            "The lead's enabled sequence already owns this next email."}
                if not sent:
                    from app.services.outreach.sales_automation_service import eligible
                    configs = (self.db.table("sales_automation").select("*")
                               .eq("company_id", self.company_id).limit(1).execute().data or [])
                    if configs and eligible(lead, configs[0]):
                        return {"success": False, "status": "not_sent", "message":
                                "Inbound automation owns this first email; no duplicate outreach sent."}
            if not reply_id and sent:
                at = datetime.fromisoformat(sent[0]["sent_at"].replace("Z", "+00:00"))
                if now - at < timedelta(days=3):
                    return {"success": True, "status": "already_contacted", "message":
                            "Email already sent; follow-up is not due for three days."}
                blocked = self._check_reply(lead, sent[0]["sent_at"], account)
                if blocked:
                    return blocked
            if not reply_id:
                # Do not chase a prospect while their answer is waiting to be handled.
                convo = (self.db.table("conversations").select("status,last_reply_at")
                         .eq("company_id", self.company_id).eq("lead_id", lead["id"])
                         .limit(1).execute().data or [])
                if convo and (convo[0].get("status") == "needs_human" or
                              (convo[0].get("last_reply_at") and (not sent or
                               convo[0]["last_reply_at"] > sent[0]["sent_at"]))):
                    return {"success": False, "status": "not_sent", "message": "Handle the lead's reply first."}
            # Reserve a unique daily slot as well as a unique message. Concurrent
            # heartbeat/chat processes cannot collectively exceed the workspace cap.
            cap = max(1, min(50, int(self.policy.get("max_daily_emails", 10))))
            day = now.date().isoformat()
            slot = None
            for index in range(cap):
                try:
                    rows = self.db.table("sales_events").insert({
                        "company_id": self.company_id, "provider": "sales_direct_limit",
                        "provider_event_id": f"{day}:{index}", "type": "sales_send_slot",
                        "status": "reserved", "lead_id": lead["id"], "payload": {"key": key},
                    }).execute().data or []
                    slot = rows[0] if rows else None
                    if slot:
                        break
                except Exception as exc:
                    if "duplicate" not in str(exc).lower() and "unique" not in str(exc).lower():
                        raise
            if not slot:
                return {"success": False, "status": "not_sent", "message": "Sales daily email limit reached."}
            try:
                rows = self.db.table("sales_events").insert({
                    "company_id": self.company_id, "provider": "sales_direct",
                    "provider_event_id": key, "type": "direct_sales_email", "status": "sending",
                    "attempts": 1, "lead_id": lead["id"], "payload": payload,
                }).execute().data or []
            except Exception as exc:
                self.db.table("sales_events").delete().eq("id", slot["id"]).eq("company_id", self.company_id).execute()
                if "duplicate" in str(exc).lower() or "unique" in str(exc).lower():
                    return {"success": False, "status": "delivery_uncertain", "duplicate": True,
                            "message": "Another worker already claimed this delivery."}
                raise
            if not rows:
                return {"success": False, "status": "not_sent", "message": "Could not reserve delivery."}
        except Exception as exc:
            return {"success": False, "status": "not_sent", "message": f"Delivery storage unavailable: {exc}"}
        event = rows[0]
        payload["delivery_id"] = event["id"]
        try:
            result = ApprovalService()._execute_outreach_email(payload)
        except Exception as exc:
            result = {"status": "delivery_uncertain", "message":
                      f"Delivery was claimed but could not be confirmed: {exc}. Check Sent mail before retrying."}
        result = {**result, "success": result.get("status") == "sent", "delivery_id": event["id"]}
        if reply_id and mark_inbound:
            ApprovalService._record_inbound_send(reply_id, result["success"], result.get("message"))
        try:
            self.db.table("sales_events").update({
                "status": "processed" if result["success"] else "failed",
                "processed_at": datetime.now(timezone.utc).isoformat(),
                "payload": {**payload, "execution_result": result},
                "last_error": None if result["success"] else result.get("message"),
            }).eq("id", event["id"]).eq("company_id", self.company_id).execute()
        except Exception:
            result.setdefault("tracking_warnings", []).append("Delivery receipt needs reconciliation; do not resend.")
        return result

    def _check_reply(self, lead, since, account):
        """Check the actual mailbox even when inbox sync has not caught up yet."""
        import asyncio
        from app.services.integrations.integration_action_service import IntegrationActionService
        stamp = int(datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp())
        email = lead["email"]
        query = (f'in:anywhere after:{stamp} (from:"{email}" OR '
                 f'((from:mailer-daemon OR from:postmaster) "{email}"))')
        try:
            check = asyncio.run(IntegrationActionService().execute(
                self.company_id, "gmail", "email.find", {"query": query, "max_results": 5},
                account_ref=account.get("account_ref")))
            data = check.get("data") or {}
            messages = data.get("messages")
            if messages is None and data.get("resultSizeEstimate") == 0:
                messages = []
            if not check.get("success") or not isinstance(messages, list):
                raise ValueError("Mailbox read could not be confirmed")
            if messages:
                # Existing plumbing records the real inbound body, opt-outs and bounces.
                from app.services.outreach.sales_automation_service import SalesAutomationService
                worker = SalesAutomationService()
                for message in messages:
                    worker._record_response({"company_id": self.company_id}, lead, message)
                return {"success": False, "status": "reply_received", "message":
                        "A reply or delivery notice arrived. Follow-up stopped; Sales will handle the reply."}
        except Exception as exc:
            return {"success": False, "status": "not_sent", "message": f"Mailbox check failed: {exc}"}
        return None


def delivery_receipts(company_id, *, since=None):
    """Report-compatible evidence; no approval or draft is created for direct sends."""
    from app.db.client import supabase
    query = (supabase.table("sales_events").select("id,status,payload,created_at")
             .eq("company_id", company_id).eq("provider", "sales_direct"))
    if since:
        query = query.gte("created_at", since.isoformat() if hasattr(since, "isoformat") else since)
    rows = query.order("created_at", desc=True).limit(500).execute().data or []
    return [{**r, "type": "outreach_email", "status":
             "sent" if (r.get("payload") or {}).get("execution_result", {}).get("status") == "sent"
             else "send failed"} for r in rows]
