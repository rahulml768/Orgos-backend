from datetime import datetime, time, timedelta, timezone
from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)

#: Kinds that are operational nags rather than something Alex wrote. They belong in the
#: list and in their own screen, but never as the headline "today's briefing" - a queue
#: reminder standing where the morning check-in should be reads as the check-in not
#: arriving, which is exactly how it was read.
_NOT_HEADLINE = {"stale_approval", "personal_reminder", "watch_alert"}


class BriefingRepository(BaseRepository):
    """Daily briefings - Alex's proactive heartbeat output."""

    def __init__(self):
        super().__init__("daily_briefings")

    def save(
        self,
        company_id: str,
        user_id: str,
        content: str,
        approvals_count: int = 0,
        tasks_count: int = 0,
        kind: str = "daily",
        subject_id: str | None = None,
    ) -> dict | None:
        record = {
            "company_id": company_id,
            "user_id": user_id,
            "content": content,
            "approvals_count": approvals_count,
            "tasks_count": tasks_count,
        }
        # kind/subject_id land with migration 058; stay writable before it has run.
        if kind and kind != "daily":
            record["kind"] = kind
        if subject_id:
            record["subject_id"] = subject_id
        try:
            result = self._db.table(self._table).insert(record).execute()
            return result.data[0] if result.data else None
        except Exception as e:
            if kind != "daily" or subject_id:
                log.warning(f"Briefing save with kind failed ({e}) - retrying plain")
                return self.save(company_id, user_id, content, approvals_count, tasks_count)
            log.warning(f"Briefing save failed: {e}")
            return None

    def last_sent_at(self, company_id: str, kind: str) -> datetime | None:
        """When the newest briefing of this kind went out, or None (none yet, or unreadable)."""
        try:
            rows = (self._db.table(self._table).select("sent_at").eq("company_id", company_id)
                    .eq("kind", kind).order("sent_at", desc=True).limit(1).execute()).data or []
            value = str(rows[0].get("sent_at") or "") if rows else ""
            moment = datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None
            return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)) if moment else None
        except Exception as e:
            log.debug(f"Briefing last_sent_at failed: {e}")
            return None

    def get_latest(self, company_id: str) -> dict | None:
        """Newest briefing that is still true.

        An incident alert is only news while its subject exists: a guardrail alert
        about a campaign that has since been deleted would otherwise sit on the
        dashboard forever, reporting spend on something that is gone. Skip those and
        fall through to the last briefing that still stands.
        """
        try:
            rows = (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .order("sent_at", desc=True)
                .limit(10)
                .execute()
            ).data or []
        except Exception as e:
            log.warning(f"Briefing get_latest failed: {e}")
            return None

        for row in rows:
            if row.get("kind") in _NOT_HEADLINE:
                continue
            if row.get("kind") == "campaign_alert" and row.get("subject_id"):
                if not self._subject_alive("campaigns", row["subject_id"]):
                    continue
            return row
        return None

    def _subject_alive(self, table: str, subject_id: str) -> bool:
        try:
            found = (self._db.table(table).select("id").eq("id", subject_id)
                     .limit(1).execute()).data
            return bool(found)
        except Exception:
            return True   # can't tell → keep showing it rather than hide a real alert

    def exists_today(self, company_id: str, *, company: dict | None = None) -> bool:
        """Has the MORNING briefing already gone out on the company's local day?

        Only the daily kind counts. This table now also holds the things Alex writes off
        his own bat during the day - a campaign alert, a meeting brief - and any of those
        landing before the briefing hour used to look exactly like "already briefed",
        silently costing the founder their morning check-in for the rest of the day.

        The filter is asked of the database first and redone here only if that fails,
        because `kind` arrives with migration 058 and an `.eq("kind", ...)` raises wherever
        that has not run yet - on which DBs nothing writes a kind either, so every row is
        the daily one and the old answer was already right.
        """
        # The send gate uses local time, so dedupe must use the identical day boundary.
        # At UTC+10 and beyond, the 09:00 row is on the prior UTC date; after UTC midnight
        # the old query forgot it and sent a second briefing on the same local day.
        from app.services.company.company_clock import local_now

        now = local_now(company_id, company=company)
        local_start = datetime.combine(now.date(), time.min, tzinfo=now.tzinfo)
        start = local_start.astimezone(timezone.utc)
        end = (local_start + timedelta(days=1)).astimezone(timezone.utc)

        def _today():
            # Rebuilt per attempt, never shared. The query builder mutates in place and
            # only reports an unknown column when it is executed, so a `base` that had
            # `.eq("kind", ...)` applied to it still carries that filter afterwards - the
            # fallback would quietly re-run the exact query that just failed.
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .gte("sent_at", start.isoformat())
                    .lt("sent_at", end.isoformat()))

        try:
            return bool(_today().eq("kind", "daily").limit(1).execute().data)
        except Exception as e:
            log.debug(f"Briefing exists_today kind filter unavailable ({e}); filtering here")
        try:
            rows = _today().limit(100).execute().data or []
        except Exception as e:
            log.warning(f"Briefing exists_today failed: {e}")
            return False
        # Written before the column existed, or via save()'s plain fallback → daily.
        return any((r.get("kind") or "daily") == "daily" for r in rows)

    def list_recent(self, company_id: str, limit: int = 30) -> list:
        """Everything Alex has written unprompted lately, newest first.

        The dashboard only ever showed `get_latest`, which was fine when there was one
        kind of thing. Now there are four - the morning briefing, a campaign alert, a
        meeting brief and the nudge after a meeting - and showing only the newest means
        the founder sees whichever happened last and never learns the others exist.
        """
        try:
            return (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .order("sent_at", desc=True)
                .limit(limit)
                .execute()
            ).data or []
        except Exception as e:
            log.warning(f"Briefing list_recent failed: {e}")
            return []

    def mark_opened(self, briefing_id: str) -> None:
        try:
            self._db.table(self._table).update(
                {"opened_at": datetime.now(timezone.utc).isoformat()}
            ).eq("id", briefing_id).is_("opened_at", "null").execute()
        except Exception as e:
            log.warning(f"Briefing mark_opened failed: {e}")
