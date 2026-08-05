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

    # ── Talent pool (people, matched across every role they apply to) ────────

    def find_by_email(self, company_id: str, email: str) -> dict | None:
        """The pool record for a person, if this company has met them before."""
        email = (email or "").strip().lower()
        if not email:
            return None
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("contact_email", email)
                    .limit(1).execute().data) or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"Listing email lookup failed: {e}")
            return None

    def patch(self, listing_id: str, data: dict) -> dict | None:
        try:
            res = self._db.table(self._table).update(data).eq("id", listing_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Listing patch failed: {e}")
            return None

    def list_all(self, company_id: str, kind: str | None = None, limit: int = 200) -> list:
        """Every pool record, not just the open ones. A talent pool whose whole point is
        history cannot filter out the people who were hired or passed over."""
        try:
            q = self._db.table(self._table).select("*").eq("company_id", company_id)
            if kind:
                q = q.eq("kind", kind)
            return q.order("created_at", desc=True).limit(limit).execute().data or []
        except Exception as e:
            log.warning(f"Listing list_all failed: {e}")
            return []

    def search(self, company_id: str, query: str = "", limit: int = 200) -> list:
        """Pool records matching free text, filtered by the database.

        This is the query that decides whether the talent pool works at scale. Reading
        rows and filtering them in Python is correct at two hundred people and silently
        wrong at a hundred thousand: the person a recruiter is looking for is simply not
        in the page that was fetched, so the search returns nothing and looks broken
        rather than slow.

        The `or` runs across the columns a person is actually found by - their name,
        their email, where they came from - plus the two text fields inside the jsonb
        profile that carry everything else. Migration 075 puts a trigram index behind
        exactly these, so an `ilike '%term%'` stays an index scan instead of becoming a
        full table read.

        An empty query is a browse, not a search, and returns the most recent records.
        """
        term = (query or "").strip()
        if not term:
            return self.list_all(company_id, limit=limit)
        # Wildcards in user input would otherwise let one character match every row.
        safe = term.replace("%", r"\%").replace("_", r"\_").replace(",", " ")
        pattern = f"%{safe}%"
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .or_(f"title.ilike.{pattern},"
                         f"contact_email.ilike.{pattern},"
                         f"source.ilike.{pattern},"
                         f"profile->>resume_text.ilike.{pattern},"
                         f"profile->>location.ilike.{pattern}")
                    .order("created_at", desc=True)
                    .limit(limit).execute().data) or []
        except Exception as e:
            # A malformed filter must not take the pool page down - fall back to the
            # recent-records browse, which is wrong-but-usable rather than an error page.
            log.warning(f"Listing search failed, falling back to recent: {e}")
            return self.list_all(company_id, limit=limit)

    def set_status(self, listing_id: str, status: str) -> dict | None:
        try:
            res = self._db.table(self._table).update({"status": status}).eq("id", listing_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Listing set_status failed: {e}")
            return None
