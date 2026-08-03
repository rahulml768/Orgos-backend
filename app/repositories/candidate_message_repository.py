"""The thread with one candidate: what we sent, and what came back.

Kept separate from the sales conversation tables on purpose - see migration 072. The
difference that matters here is the direction of the risk: a lead who is emailed twice is
an annoyance, a candidate who writes in and is never answered is the failure this whole
piece exists to remove. So the two things this file is careful about are recording every
outbound message even when nobody asked it to, and never losing an inbound one.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.db.base_repository import BaseRepository

log = get_logger(__name__)

OUTBOUND = "outbound"
INBOUND = "inbound"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CandidateMessageRepository(BaseRepository):

    def __init__(self):
        super().__init__("candidate_messages")

    def record(self, company_id: str, candidate_id: str, *, direction: str, kind: str = "reply",
               subject: str = "", body: str = "", address: str = "",
               provider: str | None = None, provider_message_id: str | None = None
               ) -> dict | None:
        """Put one message on the thread. Never raises - a thread that failed to record
        must not take down the send or the reply it was describing."""
        row = {
            "company_id": company_id, "candidate_id": candidate_id,
            "direction": direction, "kind": kind,
            "subject": subject[:300] if subject else None,
            "body": body[:20000] if body else None,
            "address": address or None,
            "provider": provider, "provider_message_id": provider_message_id,
            ("sent_at" if direction == OUTBOUND else "received_at"): _now(),
        }
        try:
            res = self._db.table(self._table).insert(row).execute()
            saved = res.data[0] if res.data else None
        except Exception as e:
            # A duplicate is the unique index doing its job, not a fault worth shouting
            # about - the message is already on the thread.
            level = log.info if "duplicate" in str(e).lower() else log.warning
            level(f"candidate message not recorded ({kind}): {e}")
            return None
        if saved and direction == OUTBOUND:
            self._answered(candidate_id)
        return saved

    def _answered(self, candidate_id: str) -> None:
        """Nobody is waiting on us any more.

        Done here rather than at each sender, because "we replied" and "an outbound message
        exists" are the same fact - and a flag cleared by hand is one every future sender
        has to remember, which is how a candidate ends up on the waiting list forever after
        being answered.
        """
        try:
            self._db.table("candidates").update(
                {"awaiting_reply_since": None}).eq("id", candidate_id).execute()
        except Exception as e:
            log.warning(f"could not clear the waiting flag for {candidate_id}: {e}")

    def thread(self, candidate_id: str, limit: int = 100) -> list:
        """The whole conversation, oldest first - the order it was lived in."""
        try:
            return (self._db.table(self._table).select("*")
                    .eq("candidate_id", candidate_id)
                    .order("created_at", desc=False).limit(limit).execute().data) or []
        except Exception as e:
            log.warning(f"candidate thread lookup failed: {e}")
            return []

    def as_transcript(self, candidate_id: str, limit: int = 40) -> str:
        """The thread as something to read before writing back.

        Plain text rather than a structure because the only consumer is a person or a
        model deciding what to say next, and both read a conversation better than a list
        of records.
        """
        lines = []
        for m in self.thread(candidate_id, limit=limit):
            who = "Us" if m.get("direction") == OUTBOUND else "Them"
            when = str(m.get("sent_at") or m.get("received_at") or "")[:16]
            subject = m.get("subject") or ""
            body = " ".join(str(m.get("body") or "").split())[:600]
            lines.append(f"[{when}] {who}: {subject}\n{body}".rstrip())
        return "\n\n".join(lines)

    def last_inbound_at(self, candidate_id: str) -> str | None:
        rows = [m for m in self.thread(candidate_id) if m.get("direction") == INBOUND]
        return rows[-1].get("received_at") if rows else None
