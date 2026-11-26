from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class CommitmentRepository(BaseRepository):
    """
    Alex's working memory - open follow-ups / promises with a lifecycle.

    Unlike `memories` (flat semantic knowledge), commitments have a status
    (open → done/cancelled) so Alex can proactively surface what's still pending
    at the start of every conversation.
    """

    def __init__(self):
        super().__init__("commitments")

    def add(
        self,
        company_id: str,
        description: str,
        owner: str = "alex",
        due_date: str | None = None,
        thread_id: str | None = None,
        source: str | None = None,
    ) -> dict | None:
        record = {
            "company_id": company_id,
            "description": description,
            "owner": owner or "alex",
            "status": "open",
        }
        if due_date:
            record["due_date"] = due_date
        if thread_id:
            record["thread_id"] = thread_id
        if source:
            record["source"] = source[:500]
        try:
            result = self._db.table(self._table).insert(record).execute()
            return result.data[0] if result.data else None
        except Exception as e:
            log.warning(f"Commitment add failed: {e}")
            return None

    def add_from_email(self, company_id: str, record: dict) -> dict | None:
        """A promise read from the founder's sent mail. None when already on file.

        Keyed on `fingerprint` (migration 121), so the same message read twice - a retry,
        a re-sync - records the promise once rather than opening two rows to chase.
        """
        row = {**record, "company_id": company_id, "status": "open", "origin": "sent_email"}
        try:
            result = (self._db.table(self._table)
                      .upsert(row, on_conflict="company_id,fingerprint", ignore_duplicates=True)
                      .execute())
            return result.data[0] if result.data else None
        except Exception as e:
            log.warning(f"Commitment add_from_email failed: {e}")
            return None

    def open_from_email(self, company_id: str, *, thread_id: str | None = None,
                        since: str | None = None, limit: int = 50) -> list:
        """Open promises read from sent mail, optionally on one thread or since a time."""
        try:
            query = (self._db.table(self._table)
                     .select("id, description, owner, due_date, status, created_at, thread_id, "
                             "kind, counterparty, counterparty_name, evidence, source_email_id")
                     .eq("company_id", company_id).eq("origin", "sent_email")
                     .eq("status", "open"))
            if thread_id:
                query = query.eq("thread_id", thread_id)
            if since:
                query = query.gte("created_at", since)
            rows = query.order("created_at", desc=True).limit(limit).execute().data or []
        except Exception as e:
            log.warning(f"Commitment open_from_email failed: {e}")
            return []
        return _this_company_only(company_id, rows)

    def get_open(self, company_id: str, limit: int = 15) -> list:
        try:
            result = (
                self._db.table(self._table)
                # thread_id included: a promise is made in one message and kept in a later
                # one on the SAME conversation, so whatever reads this list to decide what
                # has been settled needs to know which thread each promise belongs to.
                # Left out, the caller silently matched nothing and every promise stayed
                # open forever.
                .select("id, description, owner, due_date, status, created_at, thread_id")
                .eq("company_id", company_id)
                .eq("status", "open")
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
            rows = result.data or []
        except Exception as e:
            log.warning(f"Commitment get_open failed: {e}")
            return []
        return _this_company_only(company_id, rows)

    def get_by_status(self, company_id: str, status: str, limit: int = 30,
                      *, since: str | None = None, due_before: str | None = None) -> list:
        """Commitments, optionally bounded in time.

        TWO DIFFERENT DATES, because "today's action items" is two different questions and
        answering the wrong one is useless in a way that is hard to notice:

            since       when it was CAPTURED. "What came out of today" - the list somebody
                        asks for at the end of a day of meetings.
            due_before  when it is OWED. "What is due this week" - a different list, often
                        with nothing in common.

        Asked at 7pm for "everything from today", an unfiltered answer returns three weeks
        of open items and reads as though nothing was listening.
        """
        try:
            query = (
                self._db.table(self._table)
                .select("id, description, owner, due_date, status, created_at, resolved_at")
                .eq("company_id", company_id)
                .eq("status", status)
            )
            if since:
                query = query.gte("created_at", since)
            if due_before:
                # Rows with no due date are excluded rather than assumed due: a commitment
                # nobody put a date on is not overdue, and sweeping it into "due today"
                # is how a real deadline gets lost in a list of things that had none.
                query = query.not_.is_("due_date", "null").lte("due_date", due_before)
            result = query.order("created_at", desc=True).limit(limit).execute()
            return result.data or []
        except Exception as e:
            log.warning(f"Commitment get_by_status failed: {e}")
            return []

    def resolve(self, commitment_id: str, company_id: str, status: str = "done") -> dict | None:
        from datetime import datetime, timezone
        try:
            result = (
                self._db.table(self._table)
                .update({"status": status, "resolved_at": datetime.now(timezone.utc).isoformat()})
                .eq("id", commitment_id)
                .eq("company_id", company_id)
                .execute()
            )
            return result.data[0] if result.data else None
        except Exception as e:
            log.warning(f"Commitment resolve failed: {e}")
            return None

    def count_open(self, company_id: str) -> int:
        try:
            result = (
                self._db.table(self._table)
                .select("id", count="exact")
                .eq("company_id", company_id)
                .eq("status", "open")
                .execute()
            )
            return result.count or 0
        except Exception as e:
            log.warning(f"Commitment count_open failed: {e}")
            return 0


def _this_company_only(company_id: str, rows: list) -> list:
    """Promises read out of another business's mail stay out of this workspace.

    One founder's mailbox carries more than one firm; a promise a client of the other firm
    made ("correct the missing categories for three parts") reached this company's review
    as an open item of its own. Decided by the thread the promise came from.
    """
    try:
        from app.services.inbox.mail_work_gate import about_this_company
        return about_this_company(company_id, rows)
    except Exception as e:
        log.debug(f"commitment relevance unavailable: {e}")
        return rows
