from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class SearchConfigRepository(BaseRepository):
    """Per-company search profile (target audience, markets, competitors, goals…).
    Returns None gracefully if the row/table doesn't exist yet."""

    def __init__(self):
        super().__init__("search_config")

    def get(self, company_id: str) -> dict | None:
        try:
            res = (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .limit(1)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"search_config get failed (run migration 020?): {e}")
            return None

    def upsert(self, company_id: str, data: dict) -> dict | None:
        from datetime import datetime, timezone
        record = {"company_id": company_id, "updated_at": datetime.now(timezone.utc).isoformat()}
        for k in ("target_audience", "target_markets", "competitors", "goals",
                  "must_include_topics", "must_exclude_topics", "max_age_days",
                  "trusted_sources", "rss_feeds"):
            if k in data and data[k] is not None:
                record[k] = data[k]
        try:
            res = self._db.table(self._table).upsert(record, on_conflict="company_id").execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"search_config upsert failed: {e}")
            return None
