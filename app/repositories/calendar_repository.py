from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class CalendarRepository(BaseRepository):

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

    def delete_item(self, item_id: str, company_id: str) -> bool:
        try:
            self._db.table(self._table).delete().eq("id", item_id).eq("company_id", company_id).execute()
            return True
        except Exception as e:
            log.warning(f"calendar delete failed: {e}")
            return False
