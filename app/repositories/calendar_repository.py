from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class CalendarRepository(BaseRepository):

    def busy_candidates(self, company_id: str, end: str) -> list[dict]:
        """Include meetings starting before the window; caller filters actual ends.

        Paginate so an old long-running event is not lost behind recent rows.
        Errors propagate: an unreadable mirror is not an empty diary.
        """
        rows = []
        for offset in range(0, 10000, 500):
            page = (self._db.table(self._table).select("*").eq("company_id", company_id)
                    .eq("content_type", "event").lt("scheduled_at", end)
                    .order("scheduled_at", desc=True).order("id")
                    .range(offset, offset + 499).execute()).data or []
            rows.extend(page)
            if len(page) < 500:
                return rows
        raise ValueError("Calendar mirror exceeds bounded overlap scan; reconnect live calendar")

    def __init__(self) -> None:
        super().__init__("marketing_calendar_items")

    def list_range(
        self,
        company_id: str,
        start: str,
        end: str,
        *,
        status: str | None = None,
        content_type: str | None = None,
    ) -> list[dict]:
        try:
            q = (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .gte("scheduled_at", start)
                .lte("scheduled_at", end)
                .order("scheduled_at")
            )
            if status:
                q = q.eq("status", status)
            if content_type:
                q = q.eq("content_type", content_type)
            return q.execute().data or []
        except Exception as e:
            log.warning(f"calendar list_range failed: {e}")
            return []

    def list_unscheduled_drafts(self, company_id: str, limit: int = 50) -> list[dict]:
        try:
            res = (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .eq("status", "draft")
                .is_("scheduled_at", "null")
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
            return res.data or []
        except Exception as e:
            log.warning(f"calendar list_unscheduled_drafts failed: {e}")
            return []

    def get_item(self, item_id: str, company_id: str) -> dict | None:
        try:
            res = (
                self._db.table(self._table)
                .select("*")
                .eq("id", item_id)
                .eq("company_id", company_id)
                .maybe_single()
                .execute()
            )
            return res.data
        except Exception:
            return None

    def create_item(self, record: dict) -> dict | None:
        # A holding reply is not a post. One was stored as a draft, handed to the writers as copy
        # already written, and opened a new post on the next run.
        if str(record.get("content_type") or "post").lower() in ("post", "social_post"):
            from app.services.content.ended import is_refusal
            if is_refusal(str(record.get("body") or "")):
                log.warning("calendar create refused: the body is a holding reply, not a post")
                return None
        try:
            res = self._db.table(self._table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"calendar create failed: {e}")
            return None

    def update_item(self, item_id: str, company_id: str, data: dict) -> dict | None:
        data = {**data, "updated_at": datetime.now(timezone.utc).isoformat()}
        try:
            res = (
                self._db.table(self._table)
                .update(data)
                .eq("id", item_id)
                .eq("company_id", company_id)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"calendar update failed: {e}")
            return None

    # ── Rows that stand for something in another system ──────────────────────

    def get_by_external(self, company_id: str, source: str, external_id: str) -> dict | None:
        try:
            res = (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .eq("external_source", source)
                .eq("external_id", external_id)
                .limit(1)
                .execute()
            )
            rows = res.data or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"calendar external lookup failed: {e}")
            return None

    def list_by_source(self, company_id: str, source: str, limit: int = 2000) -> list[dict]:
        try:
            res = (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .eq("external_source", source)
                .limit(limit)
                .execute()
            )
            return res.data or []
        except Exception as e:
            log.warning(f"calendar source list failed: {e}")
            return []

    def list_pushable(self, company_id: str, start: str, end: str,
                      content_types: tuple = ("event",)) -> list[dict]:
        """Our own rows in this window that no provider has a copy of yet.

        `external_source is null` is the whole filter: a row that came FROM Google must
        never be pushed back to Google, which is how one meeting becomes two and then four.
        """
        try:
            res = (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .is_("external_source", "null")
                .in_("content_type", list(content_types))
                .gte("scheduled_at", start)
                .lte("scheduled_at", end)
                .neq("status", "cancelled")
                .order("scheduled_at")
                .execute()
            )
            return res.data or []
        except Exception as e:
            log.warning(f"calendar pushable list failed: {e}")
            return []

    def delete_by_source(self, company_id: str, source: str) -> int:
        """Drop every mirror of a provider's diary. Used by disconnect."""
        try:
            res = (
                self._db.table(self._table)
                .delete()
                .eq("company_id", company_id)
                .eq("external_source", source)
                .execute()
            )
            return len(res.data or [])
        except Exception as e:
            log.warning(f"calendar source delete failed: {e}")
            return 0

    def clear_external_link(self, company_id: str, source: str) -> int:
        """Forget the provider's ids on rows that are OURS but were pushed there.

        The meeting itself stays in the provider's calendar on purpose - other people have
        it in their diaries and some of them have accepted it. What goes is our claim to
        control it, so a later reconnect treats it as new rather than editing an event we
        no longer have permission to touch.
        """
        try:
            res = (
                self._db.table(self._table)
                .update({"external_id": None, "external_calendar_id": None,
                         "external_synced_at": None})
                .eq("company_id", company_id)
                .is_("external_source", "null")
                .not_.is_("external_id", "null")
                .execute()
            )
            return len(res.data or [])
        except Exception as e:
            log.warning(f"calendar external-link clear failed: {e}")
            return 0

    def delete_item(self, item_id: str, company_id: str) -> bool:
        try:
            self._db.table(self._table).delete().eq("id", item_id).eq("company_id", company_id).execute()
            return True
        except Exception as e:
            log.warning(f"calendar delete failed: {e}")
            return False
