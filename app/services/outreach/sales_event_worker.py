"""Turning what a provider told us into something the pipeline knows.

Deliberately does NOT call an agent. This layer's whole job is to be boring and correct:
find the lead, put the message on its thread, move the stage, and honour an unsubscribe.
An agent that writes back to a human comes next, and it is built on top of this - because
if a duplicate reply ever goes out, we need to already know it was not the plumbing.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.repositories.conversation_repository import (
    INBOUND, ConversationRepository, MessageRepository)
from app.repositories.lead_repository import LeadRepository
from app.repositories.sales_event_repository import (
    BOUNCED, FAILED, IGNORED, OPENED, PENDING, PROCESSED, REPLY_RECEIVED, SENT,
    UNSUBSCRIBED,
    SalesEventRepository)

log = get_logger(__name__)


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


#: How many times a single event is allowed to fail before it stops being retried and
#: starts being visible. Forever-retrying a poisonous payload is how a queue silently
#: stops moving.
MAX_ATTEMPTS = 5


class SalesEventWorker:
    """Processes stored provider events. Safe to run again: everything here is idempotent."""

    def __init__(self) -> None:
        self._events = SalesEventRepository()
        self._leads = LeadRepository()
        self._conversations = ConversationRepository()
        self._messages = MessageRepository()

    def run_once(self, *, limit: int = 50, company_id: str | None = None) -> dict:
        done = failed = skipped = 0
        for event in self._events.pending(limit=limit, company_id=company_id):
            if (event.get("attempts") or 0) >= MAX_ATTEMPTS:
                self._events.finish(event["id"], status=FAILED,
                                    error=f"gave up after {MAX_ATTEMPTS} attempts")
                failed += 1
                continue
            if not self._events.claim(event["id"]):
                skipped += 1
                continue
            try:
                outcome = self._handle(event)
            except Exception as e:                    # one bad event must not stop the queue
                log.error(f"event {event.get('id')} raised: {e}")
                retry_status = PENDING if (event.get("attempts") or 0) + 1 < MAX_ATTEMPTS else FAILED
                self._events.finish(event["id"], status=retry_status, error=str(e))
                failed += 1
                continue
            status = outcome["status"]
            if status == FAILED and (event.get("attempts") or 0) + 1 < MAX_ATTEMPTS:
                status = PENDING
            self._events.finish(event["id"], status=status,
                                error=outcome.get("error"))
            if outcome["status"] == PROCESSED:
                done += 1
            elif outcome["status"] == IGNORED:
                skipped += 1
            else:
                failed += 1
        return {"processed": done, "failed": failed, "ignored": skipped}

    # ── One event ────────────────────────────────────────────────────────────

    def _handle(self, event: dict) -> dict:
        kind = event.get("type")
        company_id = event["company_id"]
        payload = event.get("payload") or {}
        lead = self._lead_for(company_id, event, payload)

        if kind == UNSUBSCRIBED:
            # Handled even when the lead cannot be identified: an opt-out we failed to file
            # is the one failure with a legal consequence, so it is loud rather than quiet.
            if not lead:
                return {"status": FAILED,
                        "error": "unsubscribe for an unknown lead - nothing was recorded"}
            self._leads.mark_do_not_contact(lead["id"], company_id,
                                            reason="unsubscribed via provider")
            convo = self._conversations.for_lead(company_id, lead["id"], create=False)
            if convo:
                self._conversations.touch(convo["id"], company_id, direction=INBOUND,
                                          status="closed")
            return {"status": PROCESSED}

        if kind == REPLY_RECEIVED:
            if not lead:
                return {"status": FAILED,
                        "error": "reply from an address that matches no lead"}
            convo = self._conversations.for_lead(company_id, lead["id"])
            self._messages.record(
                company_id, lead_id=lead["id"], direction=INBOUND,
                subject=payload.get("subject"),
                body=payload.get("body") or payload.get("text") or "",
                conversation_id=(convo or {}).get("id"),
                provider=event.get("provider"),
                provider_message_id=payload.get("message_id"),
            )
            if convo:
                self._conversations.touch(convo["id"], company_id, direction=INBOUND)
            # The stage moves here, not in the conversation - one writer per fact. Forward
            # only: a lead at 'meeting' who writes again has not gone back to 'replied'.
            # And a reply is always a touch, whatever the stage did - a lead already at
            # 'replied' got no touch from an unchanged stage, so they looked quiet the day
            # they wrote, and Sales queued a follow-up to someone waiting on its answer.
            from app.repositories.lead_repository import STAGE_ORDER
            if STAGE_ORDER.get(lead.get("status") or "new", 0) < STAGE_ORDER["replied"]:
                self._leads.advance_stage(lead["id"], company_id, "replied",
                                          by="sales_event_worker",
                                          note=(payload.get("subject") or "")[:120])
            self._leads.update(lead["id"], company_id, {
                "last_touch_at": payload.get("received_at") or _now_iso()})
            return {"status": PROCESSED}

        if kind == BOUNCED:
            if not lead:
                return {"status": IGNORED, "error": "bounce for an unknown lead"}
            self._leads.update(lead["id"], company_id,
                               {"email_verified": False,
                                "notes": "email bounced - address is not deliverable"})
            return {"status": PROCESSED}

        if kind == SENT:
            if not lead:
                return {"status": IGNORED, "error": "send for an unknown lead"}
            self._leads.advance_stage(lead["id"], company_id, "contacted",
                                      by="sales_event_worker", note="provider confirmed email sent")
            return {"status": PROCESSED}

        # Opens are noise for a pipeline that measures replies. Stored because the
        # payload was worth keeping; not acted on, and said so rather than left pending.
        if kind == OPENED:
            return {"status": IGNORED}
        return {"status": IGNORED, "error": f"no handler for '{kind}'"}

    def _lead_for(self, company_id: str, event: dict, payload: dict) -> dict | None:
        """The lead this event is about - by id if the provider echoed ours, else by email.

        Never by company name. A provider hands back whatever we gave it, and matching a
        human reply to the wrong company is worse than not matching it at all.
        """
        if event.get("lead_id"):
            rows = self._leads.list_for_company(company_id, limit=500)
            match = [r for r in rows if str(r.get("id")) == str(event["lead_id"])]
            if match:
                return match[0]
        email = (payload.get("from") or payload.get("email") or "").strip().lower()
        if "@" in email:
            return self._leads.find_by_email(company_id, email)
        return None
