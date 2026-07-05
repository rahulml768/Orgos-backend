from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class CandidateRepository(BaseRepository):
    """A candidate = a listing/person being run through one requisition's pipeline."""

    def __init__(self):
        super().__init__("candidates")

    def create_candidate(self, data: dict) -> dict | None:
        try:
            res = self._db.table(self._table).insert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Candidate create failed: {e}")
            return None

    def list_for_requisition(self, requisition_id: str, stage: str | None = None) -> list:
        try:
            q = self._db.table(self._table).select("*").eq("requisition_id", requisition_id)
            if stage:
                q = q.eq("stage", stage)
            return q.order("created_at", desc=True).execute().data or []
        except Exception as e:
            log.warning(f"Candidate list failed: {e}")
            return []

    def patch(self, candidate_id: str, data: dict) -> dict | None:
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        try:
            res = self._db.table(self._table).update(data).eq("id", candidate_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Candidate patch failed: {e}")
            return None
