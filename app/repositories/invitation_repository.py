from datetime import datetime, timezone

from app.db.base_repository import BaseRepository


class InvitationRepository(BaseRepository):

    def __init__(self):
        super().__init__("invitations")

    def create(self, record: dict) -> dict | None:
        try:
            result = self._db.table(self._table).insert(record).execute()
            return result.data[0] if result.data else None
        except Exception as e:
            from app.core.logger import get_logger
            get_logger(__name__).error(f"Invitation insert failed: {e}")
            raise

    def find_pending_by_email(self, email: str) -> dict | None:
        """Most recent valid pending invitation for this email."""
        if not email or not str(email).strip():
            return None
        normalized = str(email).strip().lower()
        try:
            result = (
                self._db.table(self._table)
                .select("id, token, expires_at, status, email")
                .eq("status", "pending")
                .eq("email", normalized)
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            )
            rows = result.data or []
            if not rows:
                return None
            row = rows[0]
            expires = row.get("expires_at")
            if expires:
                try:
                    exp = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
                    if exp < datetime.now(timezone.utc):
                        return None
                except Exception:
                    pass
            return row
        except Exception:
            return None

    def find_by_company_email(self, company_id: str, email: str) -> dict | None:
        try:
            result = (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .eq("email", email)
                .maybe_single()
                .execute()
            )
            return result.data if result else None
        except Exception:
            return None

    def update_invitation(self, invitation_id: str, fields: dict) -> dict | None:
        try:
            result = (
                self._db.table(self._table)
                .update(fields)
                .eq("id", invitation_id)
                .execute()
            )
            return result.data[0] if result.data else None
        except Exception as e:
            from app.core.logger import get_logger
            get_logger(__name__).error(f"Invitation update failed: {e}")
            raise

    def get_by_token(self, token: str) -> dict | None:
        result = (
            self._db.table(self._table)
            .select("*, companies(name), departments(name), roles(name)")
            .eq("token", token)
            .maybe_single()
            .execute()
        )
        if not result.data:
            return None
        row = result.data
        company = row.pop("companies", None) or {}
        dept = row.pop("departments", None) or {}
        role = row.pop("roles", None) or {}
        row["company_name"] = company.get("name")
        row["department_name"] = dept.get("name")
        row["role_name"] = role.get("name")
        return row

    def list_for_company(self, company_id: str) -> list[dict]:
        try:
            result = (
                self._db.table(self._table)
                .select("*, departments(name), roles(name)")
                .eq("company_id", company_id)
                .order("created_at", desc=True)
                .execute()
            )
        except Exception:
            return []
        rows = result.data or []
        for r in rows:
            dept = r.pop("departments", None) or {}
            role = r.pop("roles", None) or {}
            r["department_name"] = dept.get("name")
            r["role_name"] = role.get("name")
        return rows

    def mark_accepted(self, invitation_id: str) -> dict | None:
        now = datetime.now(timezone.utc).isoformat()
        result = (
            self._db.table(self._table)
            .update({"status": "accepted", "accepted_at": now})
            .eq("id", invitation_id)
            .execute()
        )
        return result.data[0] if result.data else None

    def cancel(self, invitation_id: str, company_id: str) -> bool:
        result = (
            self._db.table(self._table)
            .update({"status": "cancelled"})
            .eq("id", invitation_id)
            .eq("company_id", company_id)
            .eq("status", "pending")
            .execute()
        )
        return bool(result.data)

    def get_by_id(self, invitation_id: str, company_id: str) -> dict | None:
        try:
            result = (
                self._db.table(self._table)
                .select("*")
                .eq("id", invitation_id)
                .eq("company_id", company_id)
                .maybe_single()
                .execute()
            )
            return result.data if result else None
        except Exception:
            return None
