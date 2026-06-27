from datetime import datetime, timezone, timedelta
from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class NewsRepository(BaseRepository):
    """Curated, trusted, dated news per company (filled by the RSS fetcher)."""

    def __init__(self):
        super().__init__("news_feed")

    def upsert_many(self, company_id: str, items: list[dict]) -> int:
        """Insert articles, skipping duplicates (company_id, url). Returns saved count."""
        saved = 0
        for it in items:
            url = (it.get("url") or "").strip()
            if not url:
                continue
            record = {
                "company_id": company_id,
                "source_name": it.get("source_name"),
                "source_url": it.get("source_url"),
                "source_type": it.get("source_type", "rss"),
                "title": (it.get("title") or "")[:500],
                "summary": (it.get("summary") or "")[:1000],
                "url": url,
                "published_at": it.get("published_at"),
                "relevance_score": int(it.get("relevance_score", 0)),
                "industry_tags": it.get("industry_tags") or [],
            }
            try:
                self._db.table(self._table).upsert(
                    record, on_conflict="company_id,url", ignore_duplicates=True
                ).execute()
                saved += 1
            except Exception as e:
                log.warning(f"news upsert skipped: {str(e)[:80]}")
        return saved

    def get_fresh(self, company_id: str, days: int = 7, min_score: int = 0, limit: int = 10) -> list:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        try:
            return (
                self._db.table(self._table)
                .select("title, summary, url, source_name, published_at, relevance_score")
                .eq("company_id", company_id)
                .gte("published_at", since)
                .gte("relevance_score", min_score)
                .order("relevance_score", desc=True)
                .order("published_at", desc=True)
                .limit(limit)
                .execute()
                .data or []
            )
        except Exception as e:
            log.warning(f"news get_fresh failed: {e}")
            return []

    def has_url(self, company_id: str, url: str) -> bool:
        try:
            r = (self._db.table(self._table).select("id")
                 .eq("company_id", company_id).eq("url", url).limit(1).execute())
            return bool(r.data)
        except Exception:
            return False

    def cleanup_old(self, days: int = 30) -> int:
        """Prune news older than `days` (by fetched_at) so the table doesn't grow forever."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        try:
            r = self._db.table(self._table).delete().lt("fetched_at", cutoff).execute()
            return len(r.data or [])
        except Exception as e:
            log.warning(f"news cleanup failed: {e}")
            return 0
