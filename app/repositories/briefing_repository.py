from datetime import datetime, timezone
from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class BriefingRepository(BaseRepository):
    """Daily briefings — Alex's proactive heartbeat output."""

    def __init__(self):
        super().__init__("daily_briefings")

    def save(
        self,
        company_id: str,
        user_id: str,
        content: str,
        approvals_count: int = 0,
        tasks_count: int = 0,
    ) -> dict | None:
        record = {
            "company_id": company_id,
            "user_id": user_id,
            "content": content,
            "approvals_count": approvals_count,
            "tasks_count": tasks_count,
        }
        try:
            result = self._db.table(self._table).insert(record).execute()
            return result.data[0] if result.data else None
        except Exception as e:
            log.warning(f"Briefing save failed: {e}")
            return None

    def get_latest(self, company_id: str) -> dict | None:
        try:
            result = (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .order("sent_at", desc=True)
                .limit(1)
                .execute()
            )
            return result.data[0] if result.data else None
        except Exception as e:
            log.warning(f"Briefing get_latest failed: {e}")
            return None

    def exists_today(self, company_id: str) -> bool:
        """Has a briefing already been generated today (UTC)? Prevents duplicates."""
        start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            result = (
                self._db.table(self._table)
                .select("id")
                .eq("company_id", company_id)
                .gte("sent_at", start.isoformat())
                .limit(1)
                .execute()
            )
            return bool(result.data)
        except Exception as e:
            log.warning(f"Briefing exists_today failed: {e}")
            return False

    def mark_opened(self, briefing_id: str) -> None:
        try:
            self._db.table(self._table).update(
                {"opened_at": datetime.now(timezone.utc).isoformat()}
            ).eq("id", briefing_id).is_("opened_at", "null").execute()
        except Exception as e:
            log.warning(f"Briefing mark_opened failed: {e}")
