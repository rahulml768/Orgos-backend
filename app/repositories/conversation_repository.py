"""The thread: what we said to a lead, what they said back, and what it needs now.

Stages tell you where a lead is. They cannot tell an agent what to write, because a
timestamp is not a conversation - so a reply agent built on stages alone would have had
nothing to read. These two tables are what it reads.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.db.base_repository import BaseRepository

log = get_logger(__name__)

OUTBOUND = "outbound"
INBOUND = "inbound"

#: What the thread needs now - a different question from where the lead is in the pipeline.
#: They are kept apart on purpose, and the rule that stops them drifting is that a
#: conversation never sets a pipeline stage directly: a worker does, after reading it.
AWAITING_REPLY = "awaiting_reply"   # we wrote; it is their turn
NEEDS_REPLY = "needs_reply"         # they wrote; we owe them an answer
NEEDS_HUMAN = "needs_human"         # stopped on purpose - a person must handle it
CLOSED = "closed"

#: Read as a sentence about whose turn it is, which is the only way two people notice when
#: it is wrong. A thread that sat at "awaiting_reply" AFTER they had replied said we were
#: still waiting for them - and the queue an answering agent works from is exactly this
#: field, so the ambiguity would have shown up as silence rather than as a bug.


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ConversationRepository(BaseRepository):
    """One conversation per lead, however many campaigns it took."""

    def __init__(self) -> None:
        super().__init__("conversations")

    def for_lead(self, company_id: str, lead_id: str, *,
                 create: bool = True, assigned_agent: str | None = None,
                 initial_status: str = AWAITING_REPLY,
                 needs_human_reason: str | None = None) -> dict | None:
        """The lead's thread, opened on first use.

        A lead worked twice - Q1 outbound, Q3 re-engagement - is still one thread to the
        person on the other end, so there is one row and the campaign lives on each message.
        """
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("lead_id", lead_id)
                    .limit(1).execute()).data or []
            if rows:
                return rows[0]
            if not create:
                return None
            record = {"company_id": company_id, "lead_id": lead_id,
                      "status": initial_status}
            if needs_human_reason:
                record["needs_human_reason"] = needs_human_reason[:200]
            if assigned_agent:
                record["assigned_agent"] = assigned_agent
            res = self._db.table(self._table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"conversation lookup/create failed for lead {lead_id}: {e}")
            return None

    def touch(self, conversation_id: str, company_id: str, *,
              direction: str, status: str | None = None,
              needs_human_reason: str | None = None) -> dict | None:
        at = _now()
        patch: dict = {"last_message_at": at, "updated_at": at}
        if direction == INBOUND:
            patch["last_reply_at"] = at
            patch["status"] = NEEDS_REPLY      # their turn is over; ours has started
        else:
            patch["status"] = AWAITING_REPLY
        if status:
            patch["status"] = status           # an explicit status always wins
        if needs_human_reason:
            patch["needs_human_reason"] = needs_human_reason[:200]
        try:
            r = (self._db.table(self._table).update(patch)
                 .eq("id", conversation_id).eq("company_id", company_id).execute())
            return r.data[0] if r.data else None
        except Exception as e:
            log.warning(f"conversation touch failed: {e}")
            return None

    def hand_to_human(self, conversation_id: str, company_id: str, reason: str) -> bool:
        """Stop answering and say why.

        An agent replying to a real person is the highest-risk thing here, and the risk is
        not a clumsy sentence - it is a commitment somebody then has to honour or retract.
        """
        return bool(self.touch(conversation_id, company_id, direction=OUTBOUND,
                               status=NEEDS_HUMAN, needs_human_reason=reason))

    def awaiting_human(self, company_id: str, limit: int = 50) -> list:
        return self._queue(company_id, NEEDS_HUMAN, limit)

    def needing_reply(self, company_id: str, limit: int = 50) -> list:
        """The queue an answering agent works from - threads where they spoke last."""
        return self._queue(company_id, NEEDS_REPLY, limit)

    def _queue(self, company_id: str, status: str, limit: int) -> list:
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("status", status)
                    .order("last_reply_at", desc=True).limit(limit).execute()).data or []
        except Exception as e:
            log.warning(f"conversation queue read failed: {e}")
            return []


class MessageRepository(BaseRepository):
    """Every message, both directions - the thread an agent reads before it writes."""

    def __init__(self) -> None:
        super().__init__("messages")

    def record(self, company_id: str, *, lead_id: str, direction: str,
               body: str, subject: str | None = None,
               conversation_id: str | None = None, campaign_id: str | None = None,
               provider: str | None = None, provider_message_id: str | None = None,
               channel: str = "email", sent: bool = True) -> dict | None:
        """Store one message. Returns None if it could not be stored - never silently.

        A provider redelivers, a retry runs, an import is re-run. The unique index on
        (company, provider, provider_message_id) means the second copy is rejected rather
        than added, because a duplicated message makes an agent answer the same sentence
        twice.
        """
        at = _now()
        record = {k: v for k, v in {
            "company_id": company_id, "lead_id": lead_id,
            "conversation_id": conversation_id, "campaign_id": campaign_id,
            "direction": direction, "channel": channel,
            "provider": provider, "provider_message_id": provider_message_id,
            "subject": (subject or "").strip() or None,
            "body": (body or "").strip() or None,
            "sent_at": at if direction == OUTBOUND and sent else None,
            "received_at": at if direction == INBOUND else None,
        }.items() if v is not None}
        try:
            res = self._db.table(self._table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            # A duplicate is the index doing its job, not a failure worth alarming about.
            if "duplicate" in str(e).lower() or "unique" in str(e).lower():
                log.info(f"message already recorded ({provider_message_id}) - ignoring")
                return None
            log.warning(f"message record failed: {e}")
            return None

    def thread(self, company_id: str, conversation_id: str, limit: int = 40) -> list:
        """The conversation in order, oldest first - which is how it is read."""
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("conversation_id", conversation_id)
                    .order("created_at").limit(limit).execute()).data or []
        except Exception as e:
            log.warning(f"thread read failed: {e}")
            return []

    @staticmethod
    def as_transcript(messages: list[dict], *, us: str = "Us", them: str = "Them") -> str:
        """The thread as something a model can read, in the order it happened."""
        lines = []
        for m in messages:
            who = us if m.get("direction") == OUTBOUND else them
            if m.get("direction") == OUTBOUND and not m.get("sent_at"):
                who += " (draft; not sent)"
            when = (m.get("sent_at") or m.get("received_at") or "")[:16]
            subject = f" — {m['subject']}" if m.get("subject") else ""
            lines.append(f"[{when}] {who}{subject}\n{(m.get('body') or '').strip()}")
        return "\n\n".join(lines)


class SalesCampaignRepository(BaseRepository):
    """A mirror of the sending platform's campaign, not the source of truth.

    Named for the table it owns, because `CampaignRepository` already exists for marketing's
    `campaigns` - two classes with one name and different tables is a mistake waiting for
    somebody to import the wrong one and wonder why their rows vanished.

    Smartlead, Instantly, Lemlist and Apollo own the sending. This row exists so a message
    can say which campaign produced it, and so a provider's id can be found again after a
    failure - `provider` is a name, not a coupling.
    """

    def __init__(self) -> None:
        super().__init__("sales_campaigns")

    def upsert(self, company_id: str, *, name: str, provider: str | None = None,
               provider_campaign_id: str | None = None, goal: str | None = None,
               status: str = "draft") -> dict | None:
        try:
            if provider_campaign_id:
                rows = (self._db.table(self._table).select("*")
                        .eq("company_id", company_id).eq("provider", provider or "")
                        .eq("provider_campaign_id", provider_campaign_id)
                        .limit(1).execute()).data or []
                if rows:
                    return rows[0]
            record = {k: v for k, v in {
                "company_id": company_id, "name": name, "provider": provider,
                "provider_campaign_id": provider_campaign_id, "goal": goal,
                "status": status,
            }.items() if v is not None}
            res = self._db.table(self._table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"campaign upsert failed: {e}")
            return None

    def list_for_company(self, company_id: str, limit: int = 100) -> list:
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .order("created_at", desc=True).limit(limit).execute()).data or []
        except Exception as e:
            log.warning(f"campaign list failed: {e}")
            return []
