from datetime import datetime, timezone

from app.core.logger import get_logger
from app.db.base_repository import BaseRepository

log = get_logger(__name__)


class WorkCommentRepository(BaseRepository):
    """Comments on a work item. Always read and written with the company id: a comment id from
    another workspace is a miss, never somebody else's text."""

    def __init__(self):
        super().__init__("work_comments")

    def for_task(self, company_id: str, task_id: str, limit: int = 200) -> list[dict]:
        rows = (self._db.table(self._table).select("*")
                .eq("company_id", company_id).eq("task_id", task_id)
                .is_("deleted_at", "null")
                .order("created_at").limit(limit).execute().data) or []
        return rows

    def add(self, company_id: str, task_id: str, author_id: str, author_name: str, body: str) -> dict | None:
        rows = (self._db.table(self._table).insert({
            "company_id": company_id, "task_id": task_id, "author_id": author_id,
            "author_name": author_name, "body": body,
        }).execute().data) or []
        return rows[0] if rows else None

    def get(self, company_id: str, comment_id: str) -> dict | None:
        rows = (self._db.table(self._table).select("*")
                .eq("company_id", company_id).eq("id", comment_id)
                .is_("deleted_at", "null").limit(1).execute().data) or []
        return rows[0] if rows else None

    def remove(self, company_id: str, comment_id: str) -> bool:
        rows = (self._db.table(self._table)
                .update({"deleted_at": datetime.now(timezone.utc).isoformat()})
                .eq("company_id", company_id).eq("id", comment_id).execute().data) or []
        return bool(rows)

    def count_for_tasks(self, company_id: str, task_ids: list[str]) -> dict[str, int]:
        if not task_ids:
            return {}
        rows = (self._db.table(self._table).select("task_id")
                .eq("company_id", company_id).in_("task_id", task_ids)
                .is_("deleted_at", "null").execute().data) or []
        out: dict[str, int] = {}
        for r in rows:
            out[r["task_id"]] = out.get(r["task_id"], 0) + 1
        return out
