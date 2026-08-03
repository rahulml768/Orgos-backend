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

    def list_for_listing(self, listing_id: str) -> list:
        """Every application this person has ever made - the pool record is what ties
        their separate candidate rows together."""
        try:
            return (self._db.table(self._table).select("*")
                    .eq("listing_id", listing_id)
                    .order("created_at", desc=True).execute().data) or []
        except Exception as e:
            log.warning(f"Candidate history lookup failed: {e}")
            return []

    def list_for_listings(self, listing_ids: list) -> list:
        """History for a batch of people at once - a pipeline board asks about every
        candidate on it, and that should not be one query each."""
        ids = [i for i in dict.fromkeys(listing_ids) if i]
        if not ids:
            return []
        try:
            return (self._db.table(self._table).select("id,listing_id,requisition_id,stage")
                    .in_("listing_id", ids).execute().data) or []
        except Exception as e:
            log.warning(f"Candidate batch history lookup failed: {e}")
            return []

    def waiting_at(self, company_id: str, stage: str, limit: int = 50) -> list:
        """Candidates sitting at one stage, longest-waiting first.

        Oldest first is the whole point: whoever applied on Friday should be looked at
        before whoever applied this morning. Newest-first - the order every other listing
        here uses, because a person browsing wants the latest - would quietly starve the
        exact candidate who has been waiting longest.
        """
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("stage", stage)
                    .order("created_at", desc=False).limit(limit).execute().data) or []
        except Exception as e:
            log.warning(f"Candidate stage lookup failed: {e}")
            return []

    def patch(self, candidate_id: str, data: dict) -> dict | None:
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        try:
            res = self._db.table(self._table).update(data).eq("id", candidate_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Candidate patch failed: {e}")
            return None
