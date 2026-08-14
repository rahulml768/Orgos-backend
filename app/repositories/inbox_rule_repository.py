"""Decisions this workspace has already made about a sender.

Small on purpose. The value is not in the storage - it is in what is refused: there is no
way to write `drop` from here, because the check constraint permits only hold and surface.
A rule that hides mail permanently cannot be created by learning, by a model, or by a
mistake in a caller, because the column will not hold the word.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.db.base_repository import BaseRepository

log = get_logger(__name__)

#: Everything a rule may say. Enforced in the schema too - this is the reminder, not the
#: guard.
VERDICTS = ("hold", "surface")


class InboxRuleRepository(BaseRepository):

    def __init__(self):
        super().__init__("inbox_sender_rules")

    def active_rules(self, company_id: str) -> dict[str, dict]:
        """Every live rule, keyed by sender address.

        One read per pass rather than one per message: a mailbox pass looks at fifty
        messages from a handful of senders, and fifty round trips to learn the same three
        answers is how a free tier stops being free.
        """
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("active", True)
                    .execute().data or [])
        except Exception as e:
            # A rules table that cannot be read means no rules, which sends everything on
            # to the tiers below. Slower and more expensive - never wrong.
            log.warning(f"inbox rules unreadable: {e}")
            return {}
        return {str(r.get("sender") or "").strip().lower(): r for r in rows if r.get("sender")}

    def teach(self, company_id: str, sender: str, verdict: str, *,
              reason: str = "", evidence_count: int = 1,
              created_by: str = "model") -> dict | None:
        """Record a decision about a sender.

        A founder teaching something overrides a rule the model proposed, and never the
        other way round: the model may not quietly revise a person's explicit instruction.
        """
        sender = (sender or "").strip().lower()
        if not sender or verdict not in VERDICTS:
            return None

        existing = self.active_rules(company_id).get(sender)
        if existing and existing.get("created_by") == "founder" and created_by != "founder":
            log.info(f"inbox rules: leaving the founder's own rule for {sender} alone")
            return existing

        record = {
            "company_id": company_id,
            "sender": sender,
            "verdict": verdict,
            "reason": (reason or "")[:500] or None,
            "evidence_count": max(1, int(evidence_count or 1)),
            "created_by": created_by,
            "active": True,
        }
        try:
            res = self._db.table(self._table).upsert(
                record, on_conflict="company_id,sender").execute()
            log.info(f"inbox rules: {sender} -> {verdict} (by {created_by})")
            return (res.data or [None])[0]
        except Exception as e:
            log.warning(f"could not record the rule for {sender}: {e}")
            return None

    def forget(self, company_id: str, sender: str) -> bool:
        """Withdraw a rule. Deactivated rather than deleted - "why did this stop being
        held?" has to stay answerable after somebody undoes it."""
        try:
            (self._db.table(self._table).update({"active": False})
             .eq("company_id", company_id)
             .eq("sender", (sender or "").strip().lower()).execute())
            return True
        except Exception as e:
            log.warning(f"could not withdraw the rule for {sender}: {e}")
            return False

    def mark_applied(self, rule_ids: list[str]) -> None:
        """When a rule last did something.

        A rule nobody has used for months is one whose sender has stopped writing, or whose
        reason has gone stale - and both are worth being able to see before trusting it.
        """
        if not rule_ids:
            return
        try:
            (self._db.table(self._table)
             .update({"last_applied_at": datetime.now(timezone.utc).isoformat()})
             .in_("id", rule_ids).execute())
        except Exception as e:
            log.debug(f"could not stamp applied rules: {e}")
