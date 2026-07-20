from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.repositories.blog_repository import slugify
from app.core.logger import get_logger

log = get_logger(__name__)


class LandingPageRepository(BaseRepository):
    """Landing pages — written by demand gen, live only after a human approves."""

    def __init__(self):
        super().__init__("landing_pages")

    def create_draft(self, company_id: str, data: dict) -> dict | None:
        title = (data.get("title") or "").strip()
        content = data.get("content") or {}
        if not title or not content.get("headline"):
            return None
        record = {
            "company_id": company_id,
            "slug": self._unique_slug(company_id, data.get("slug") or slugify(title)),
            "title": title,
            "offer": (data.get("offer") or "").strip() or None,
            "content": content,
            "form_fields": data.get("form_fields") or [],
            "goal": (data.get("goal") or "demo").strip(),
            "meta_description": (data.get("meta_description") or "").strip() or None,
            "og_image_path": data.get("og_image_path"),
            "author": data.get("author"),
            "status": "draft",
        }
        try:
            r = self._db.table(self._table).insert(record).execute()
            return r.data[0] if r.data else None
        except Exception as e:
            log.warning(f"landing page draft failed: {e}")
            return None

    def _unique_slug(self, company_id: str, base: str) -> str:
        slug, n = base, 2
        while self.get_by_slug(company_id, slug, published_only=False):
            slug = f"{base}-{n}"
            n += 1
            if n > 50:
                break
        return slug

    def publish(self, page_id: str, company_id: str) -> dict | None:
        return self.update(page_id, company_id, {
            "status": "published",
            "published_at": datetime.now(timezone.utc).isoformat(),
        })

    def update(self, page_id: str, company_id: str, data: dict) -> dict | None:
        data = {**data, "updated_at": datetime.now(timezone.utc).isoformat()}
        try:
            r = (self._db.table(self._table).update(data)
                 .eq("id", page_id).eq("company_id", company_id).execute())
            return r.data[0] if r.data else None
        except Exception as e:
            log.warning(f"landing page update failed: {e}")
            return None

    def get_by_slug(self, company_id: str, slug: str, *, published_only: bool = True) -> dict | None:
        try:
            q = (self._db.table(self._table).select("*")
                 .eq("company_id", company_id).ilike("slug", (slug or "").strip()))
            if published_only:
                q = q.eq("status", "published")
            rows = q.limit(1).execute().data or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"landing page lookup failed: {e}")
            return None

    def get_by_id(self, page_id: str, company_id: str) -> dict | None:
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("id", page_id).eq("company_id", company_id).limit(1).execute()).data or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"landing page get failed: {e}")
            return None

    def list_for_company(self, company_id: str, *, status: str | None = None,
                         limit: int = 50) -> list:
        try:
            q = (self._db.table(self._table)
                 .select("id,slug,title,offer,goal,status,author,published_at")
                 .eq("company_id", company_id).limit(limit)
                 .order("created_at", desc=True))
            if status:
                q = q.eq("status", status)
            return q.execute().data or []
        except Exception as e:
            log.warning(f"landing page list failed: {e}")
            return []
