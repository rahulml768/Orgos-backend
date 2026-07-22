from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)

VALID_KINDS = ("profile", "preference", "learning")


class PreferenceRepository(BaseRepository):
    """How Alex adapts to the user - personalization facts + learned corrections."""

    def __init__(self):
        # Separate append-many log; the structured one-row-per-user
        # `user_preferences` table (migration 013) is a different concern.
        super().__init__("user_insights")

    def add(
        self,
        company_id: str,
        content: str,
        kind: str = "preference",
        user_id: str | None = None,
        source: str | None = None,
    ) -> dict | None:
        if kind not in VALID_KINDS:
            kind = "preference"
        record = {
            "company_id": company_id,
            "content": content,
            "kind": kind,
            "active": True,
        }
        if user_id:
            record["user_id"] = user_id
        if source:
            record["source"] = source
        try:
            result = self._db.table(self._table).insert(record).execute()
            return result.data[0] if result.data else None
        except Exception as e:
            log.warning(f"Preference add failed: {e}")
            return None

    def get_active(self, company_id: str, limit: int = 30) -> list:
        try:
            result = (
                self._db.table(self._table)
                .select("id, kind, content, source, created_at")
                .eq("company_id", company_id)
                .eq("active", True)
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
            return result.data or []
        except Exception as e:
            log.warning(f"Preference get_active failed: {e}")
            return []

    def deactivate(self, pref_id: str, company_id: str) -> None:
        try:
            self._db.table(self._table).update({"active": False}).eq(
                "id", pref_id
            ).eq("company_id", company_id).execute()
        except Exception as e:
            log.warning(f"Preference deactivate failed: {e}")
