import re
import unicodedata
from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


def slugify(title: str) -> str:
    """A URL-safe slug. Kept deterministic so the same title yields the same address."""
    text = unicodedata.normalize("NFKD", title or "").encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return (text or "post")[:80]


class BlogRepository(BaseRepository):
    """Blog posts — drafted by agents, published only after a human approves."""

    def __init__(self):
        super().__init__("blog_posts")

    def create_draft(self, company_id: str, data: dict) -> dict | None:
        title = (data.get("title") or "").strip()
        if not title or not (data.get("body_markdown") or "").strip():
            return None
        record = {
            "company_id": company_id,
            "slug": self._unique_slug(company_id, data.get("slug") or slugify(title)),
            "title": title,
            "excerpt": (data.get("excerpt") or "").strip() or None,
            "body_markdown": data["body_markdown"],
            "meta_description": (data.get("meta_description") or "").strip() or None,
            "og_image_path": data.get("og_image_path"),
            "keywords": data.get("keywords") or None,
            "author": data.get("author"),
            "status": "draft",
        }
        try:
            r = self._db.table(self._table).insert(record).execute()
            return r.data[0] if r.data else None
        except Exception as e:
            log.warning(f"blog draft failed: {e}")
            return None

    def _unique_slug(self, company_id: str, base: str) -> str:
        """Never silently reuse an address — a second post at a live URL replaces the
        first in every link that already points there."""
        slug, n = base, 2
        while self.get_by_slug(company_id, slug, published_only=False):
            slug = f"{base}-{n}"
            n += 1
            if n > 50:
                break
        return slug

    def publish(self, post_id: str, company_id: str) -> dict | None:
        return self.update(post_id, company_id, {
            "status": "published",
            "published_at": datetime.now(timezone.utc).isoformat(),
        })

    def update(self, post_id: str, company_id: str, data: dict) -> dict | None:
        data = {**data, "updated_at": datetime.now(timezone.utc).isoformat()}
        try:
            r = (self._db.table(self._table).update(data)
                 .eq("id", post_id).eq("company_id", company_id).execute())
            return r.data[0] if r.data else None
        except Exception as e:
            log.warning(f"blog update failed: {e}")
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
            log.warning(f"blog lookup failed: {e}")
            return None

    def get_by_id(self, post_id: str, company_id: str) -> dict | None:
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("id", post_id).eq("company_id", company_id).limit(1).execute()).data or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"blog get failed: {e}")
            return None

    def list_for_company(self, company_id: str, *, status: str | None = None,
                         limit: int = 50) -> list:
        try:
            q = (self._db.table(self._table)
                 .select("id,slug,title,excerpt,status,author,published_at,keywords,og_image_path")
                 .eq("company_id", company_id).limit(limit))
            if status:
                q = q.eq("status", status)
            # Published posts read newest-first by publish date; drafts have none yet.
            q = q.order("published_at", desc=True) if status == "published" \
                else q.order("created_at", desc=True)
            return q.execute().data or []
        except Exception as e:
            log.warning(f"blog list failed: {e}")
            return []
