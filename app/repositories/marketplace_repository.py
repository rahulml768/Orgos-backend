from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class MarketplaceRepository(BaseRepository):
    """The GLOBAL registry of third-party (external) agents vendors publish.

    Unlike marketplace_listings this has NO company_id — a registry row is a product
    offered to everyone. A company "hires" one by importing it into its own pool.
    """

    def __init__(self):
        super().__init__("marketplace_agents")

    def create_agent(self, data: dict) -> dict | None:
        try:
            res = self._db.table(self._table).insert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Marketplace create failed: {e}")
            return None

    def get_by_id(self, agent_id) -> dict | None:
        """Guarded override of BaseRepository.get_by_id: the service looks up by id OR
        slug, so a slug passed here (not a uuid) must return None cleanly rather than
        raise on the uuid cast — and a missing table must not 500 either."""
        try:
            res = (self._db.table(self._table).select("*")
                   .eq("id", str(agent_id)).maybe_single().execute())
            return res.data if res else None
        except Exception as e:
            log.info(f"Marketplace get_by_id miss ({agent_id}): {e}")
            return None

    def get_by_slug(self, slug: str) -> dict | None:
        try:
            res = (self._db.table(self._table).select("*")
                   .eq("slug", slug).maybe_single().execute())
            return res.data if res else None
        except Exception as e:
            log.warning(f"Marketplace get_by_slug failed: {e}")
            return None

    def list_verified(self, limit: int = 100) -> list:
        try:
            return (self._db.table(self._table).select("*")
                    .eq("status", "verified")
                    .order("verified_at", desc=True).limit(limit).execute().data or [])
        except Exception as e:
            log.warning(f"Marketplace list_verified failed: {e}")
            return []

    def list_all(self, status: str | None = None, limit: int = 200) -> list:
        try:
            q = self._db.table(self._table).select("*")
            if status:
                q = q.eq("status", status)
            return q.order("created_at", desc=True).limit(limit).execute().data or []
        except Exception as e:
            log.warning(f"Marketplace list_all failed: {e}")
            return []

    def patch(self, agent_id: str, patch: dict) -> dict | None:
        try:
            patch = {**patch, "updated_at": datetime.now(timezone.utc).isoformat()}
            res = self._db.table(self._table).update(patch).eq("id", agent_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Marketplace patch failed: {e}")
            return None
