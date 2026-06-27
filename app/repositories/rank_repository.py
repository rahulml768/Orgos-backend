from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class RankRepository(BaseRepository):
    """Keyword position snapshots over time (SEO rank tracking)."""

    def __init__(self):
        super().__init__("rank_snapshots")

    def add_snapshot(
        self, company_id: str, keyword: str, *, position: int | None,
        url: str | None = None, search_engine: str = "google",
        location: str | None = None, source: str = "best_effort",
        department_id: str | None = None,
    ) -> dict | None:
        record = {
            "company_id": company_id, "keyword": keyword, "position": position,
            "search_engine": search_engine, "source": source,
        }
        for k, v in (("url", url), ("location", location), ("department_id", department_id)):
            if v is not None:
                record[k] = v
        try:
            r = self._db.table(self._table).insert(record).execute()
            return r.data[0] if r.data else None
        except Exception as e:
            log.warning(f"rank add_snapshot failed (migration 024 applied?): {e}")
            return None

    def latest_two(self, company_id: str, keyword: str) -> list:
        """Most recent two snapshots for a keyword (for trend ↑/↓)."""
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("keyword", keyword)
                    .order("captured_at", desc=True).limit(2).execute().data or [])
        except Exception as e:
            log.warning(f"rank latest_two failed: {e}")
            return []

    def history(self, company_id: str, *, keyword: str | None = None, limit: int = 200) -> list:
        try:
            q = self._db.table(self._table).select("*").eq("company_id", company_id)
            if keyword:
                q = q.eq("keyword", keyword)
            return q.order("captured_at", desc=True).limit(limit).execute().data or []
        except Exception as e:
            log.warning(f"rank history failed: {e}")
            return []
