import uuid
import bcrypt
from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class UserRepository(BaseRepository):

    def __init__(self):
        super().__init__("users_profile")

    def get_by_user_id(self, user_id: str):
        return self.find_one(id=user_id)

    def get_display_names(self, user_ids: list) -> dict:
        """Map user id -> display name, for attributing a recorded action to a person.
        Falls back to email when a profile has no name set."""
        ids = [str(u) for u in dict.fromkeys(user_ids) if u]
        if not ids:
            return {}
        try:
            result = (
                self._db.table(self._table)
                .select("id, email, first_name, last_name")
                .in_("id", ids)
                .execute()
            )
        except Exception:
            return {}
        names = {}
        for row in result.data or []:
            full = " ".join(
                p for p in (row.get("first_name"), row.get("last_name")) if p
            ).strip()
            name = full or row.get("email")
            if name:
                names[str(row.get("id"))] = name
        return names

    def find_by_email(self, email: str) -> dict | None:
        normalized = (email or "").strip().lower()
        if not normalized:
            return None
        result = (
            self._db.table(self._table)
            .select("*")
            .ilike("email", normalized)
            .limit(1)
            .execute()
        )
        rows = result.data or []
        return rows[0] if rows else None

    def create_user(
        self,
        email: str,
        password: str,
        first_name: str = "",
        last_name: str = "",
    ) -> dict:
        user_id = str(uuid.uuid4())
        password_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
        row = {
            "id": user_id,
            "email": email.strip().lower(),
            "first_name": first_name,
            "last_name": last_name,
            "password_hash": password_hash,
            "is_email_verified": True,
        }
        result = self._db.table(self._table).insert(row).execute()
        return result.data[0]

    def verify_password(self, profile: dict, password: str) -> bool:
        stored = profile.get("password_hash")
        if not stored:
            return False
        try:
            return bcrypt.checkpw(password.encode("utf-8"), stored.encode("utf-8"))
        except Exception:
            return False

    def update_profile(self, user_id: str, data: dict) -> dict | None:
        if not data:
            return self.get_by_user_id(user_id)
        result = (
            self._db.table(self._table)
            .update(data)
            .eq("id", user_id)
            .execute()
        )
        return result.data[0] if result.data else None

    def upsert_profile(self, data: dict):
        result = self._db.table(self._table).upsert(data, on_conflict="id").execute()
        return result.data[0] if result.data else None

    # ── Which workspace this person actually works in ────────────────────────

    def set_last_active_company(self, user_id: str, company_id: str) -> bool:
        """Remember where they were last working, from any surface.

        The durable counterpart to `UserSessionRepository.set_active_workspace`: that says
        what is open in the app right now, this survives closing it. Best-effort - failing
        to record where someone was must never cost them the answer they asked for.
        """
        if not (user_id and company_id):
            return False
        try:
            self._db.table(self._table).update(
                {"last_active_company_id": company_id}).eq("id", user_id).execute()
            return True
        except Exception as e:
            # Migration 084 may not have run yet; the caller has other ways to resolve.
            log.debug(f"last active company not recorded: {e}")
            return False

    def get_last_active_company(self, user_id: str) -> str | None:
        if not user_id:
            return None
        try:
            row = self.find_one(id=user_id) or {}
            return row.get("last_active_company_id") or None
        except Exception as e:
            log.debug(f"last active company unreadable: {e}")
            return None


class UserSessionRepository(BaseRepository):

    def __init__(self):
        super().__init__("user_sessions")

    def get_active_session(self, user_id: str):
        result = (
            self._db.table(self._table)
            .select("*, companies(*)")
            .eq("user_id", user_id)
            .maybe_single()
            .execute()
        )
        return result.data if result else None

    def set_active_workspace(self, user_id: str, company_id: str):
        result = self._db.table(self._table).upsert(
            {"user_id": user_id, "active_company_id": company_id},
            on_conflict="user_id"
        ).execute()
        return result.data[0] if result.data else None
