from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class CompanyRepository(BaseRepository):

    def __init__(self):
        super().__init__("companies")

    def get_by_owner(self, owner_id: str) -> list:
        return self.find_many(owner_id=owner_id)

    # ── Public identity (careers page, and whatever else goes public later) ──

    def get_by_public_slug(self, slug: str) -> dict | None:
        try:
            rows = (self._db.table(self._table).select("*")
                    .ilike("public_slug", (slug or "").strip()).limit(1).execute().data) or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"Company slug lookup failed: {e}")
            return None

    def ensure_public_slug(self, company: dict) -> str | None:
        """Mint a company's public address on first use, then never move it - a careers
        link a candidate already has must keep working even if the company is renamed."""
        if company.get("public_slug"):
            return company["public_slug"]
        from app.repositories.blog_repository import slugify
        root = slugify(company.get("name") or "company")
        slug, n = root, 2
        while self.get_by_public_slug(slug):
            slug = f"{root}-{n}"
            n += 1
            if n > 50:
                return None
        try:
            self._db.table(self._table).update({"public_slug": slug}).eq("id", company["id"]).execute()
            return slug
        except Exception as e:
            log.warning(f"Company slug mint failed: {e}")
            return None

    def get_with_members(self, company_id: str):
        result = (
            self._db.table(self._table)
            .select("*, company_members(*, roles(*))")
            .eq("id", company_id)
            .maybe_single()
            .execute()
        )
        return result.data


class CompanyMemberRepository(BaseRepository):

    def __init__(self):
        super().__init__("company_members")

    def get_members(self, company_id: str) -> list:
        result = (
            self._db.table(self._table)
            .select("*, roles(*), users_profile(*)")
            .eq("company_id", company_id)
            .execute()
        )
        return result.data or []

    def get_user_role(self, company_id: str, user_id: str):
        result = (
            self._db.table(self._table)
            .select("*, roles(*)")
            .eq("company_id", company_id)
            .eq("user_id", user_id)
            .maybe_single()
            .execute()
        )
        return result.data if result else None
