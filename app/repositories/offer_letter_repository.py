from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class OfferLetterRepository(BaseRepository):
    """Offer letters. A renegotiated offer is a new version, never an edit of the one
    the candidate already read."""

    def __init__(self):
        super().__init__("offer_letters")

    def create_offer(self, data: dict) -> dict | None:
        try:
            res = self._db.table(self._table).insert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Offer letter create failed: {e}")
            return None

    def list_for_candidate(self, candidate_id: str) -> list:
        try:
            return (self._db.table(self._table).select("*")
                    .eq("candidate_id", candidate_id)
                    .order("version", desc=True).execute().data) or []
        except Exception as e:
            log.warning(f"Offer letter list failed: {e}")
            return []

    def latest_for_candidate(self, candidate_id: str) -> dict | None:
        rows = self.list_for_candidate(candidate_id)
        return rows[0] if rows else None

    def patch(self, offer_id: str, data: dict) -> dict | None:
        data = {**data, "updated_at": datetime.now(timezone.utc).isoformat()}
        try:
            res = self._db.table(self._table).update(data).eq("id", offer_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Offer letter patch failed: {e}")
            return None
