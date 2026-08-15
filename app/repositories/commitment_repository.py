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
            return result.data or []
        except Exception as e:
            log.warning(f"Commitment get_open failed: {e}")
            return []

    def get_by_status(self, company_id: str, status: str, limit: int = 30) -> list:
        try:
            result = (
                self._db.table(self._table)
                .select("id, description, owner, due_date, status, created_at, resolved_at")
                .eq("company_id", company_id)
                .eq("status", status)
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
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
