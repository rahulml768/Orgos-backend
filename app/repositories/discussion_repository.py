from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class DiscussionRepository(BaseRepository):

    def __init__(self) -> None:
        super().__init__("discussion_channels")

    def list_channels(self, company_id: str) -> list[dict]:
        try:
            res = (
                self._db.table(self._table)
                .select("id, company_id, department_id, slug, name, created_at, departments(name)")
                .eq("company_id", company_id)
                .order("name")
                .execute()
            )
            rows = res.data or []
            for r in rows:
                dept = r.pop("departments", None)
                r["department_name"] = dept["name"] if dept else None
            return rows
        except Exception as e:
            log.warning(f"list_channels failed: {e}")
            return []

    def get_channel(self, channel_id: str, company_id: str) -> dict | None:
        try:
            res = (
                self._db.table(self._table)
                .select("id, company_id, department_id, slug, name, created_at, departments(name)")
                .eq("id", channel_id)
                .eq("company_id", company_id)
                .maybe_single()
                .execute()
            )
            if not res.data:
                return None
            row = res.data
            dept = row.pop("departments", None)
            row["department_name"] = dept["name"] if dept else None
            return row
        except Exception:
            return None

    def find_by_slug(self, company_id: str, slug: str) -> dict | None:
        try:
            res = (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .eq("slug", slug)
                .maybe_single()
                .execute()
            )
            return res.data
        except Exception:
            return None

    def create_channel(self, record: dict) -> dict | None:
        try:
            res = self._db.table(self._table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"create_channel failed: {e}")
            return None

    def list_messages(self, channel_id: str, company_id: str, limit: int = 100) -> list[dict]:
        try:
            res = (
                self._db.table("discussion_messages")
                .select("id, channel_id, sender_type, sender_name, employee_id, content, created_at")
                .eq("channel_id", channel_id)
                .eq("company_id", company_id)
                .order("created_at")
                .limit(limit)
                .execute()
            )
            return res.data or []
        except Exception as e:
            log.warning(f"list_messages failed: {e}")
            return []

    def add_message(self, record: dict) -> dict | None:
        try:
            res = self._db.table("discussion_messages").insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"add_message failed: {e}")
            return None
