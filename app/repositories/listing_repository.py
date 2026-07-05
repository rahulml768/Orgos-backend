from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class ListingRepository(BaseRepository):
    """Marketplace listings = the candidate pool / inbound board (human & agent)."""

    def __init__(self):
        super().__init__("marketplace_listings")

    def create_listing(self, data: dict) -> dict | None:
        try:
            res = self._db.table(self._table).insert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Listing create failed: {e}")
            return None

    def list_open(self, company_id: str, kind: str | None = None, limit: int = 50) -> list:
        try:
            q = self._db.table(self._table).select("*").eq("company_id", company_id).eq("status", "open")
            if kind:
                q = q.eq("kind", kind)
            return q.order("created_at", desc=True).limit(limit).execute().data or []
        except Exception as e:
            log.warning(f"Listing list failed: {e}")
            return []

    def set_status(self, listing_id: str, status: str) -> dict | None:
        try:
            res = self._db.table(self._table).update({"status": status}).eq("id", listing_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Listing set_status failed: {e}")
            return None
