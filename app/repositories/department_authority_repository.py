from app.db.base_repository import BaseRepository


class DepartmentAuthorityRepository(BaseRepository):

    def __init__(self):
        super().__init__("department_authorities")

    def get_active_for_user(self, company_id: str, user_id: str) -> list[dict]:
        try:
            result = (
                self._db.table(self._table)
                .select("*, departments(id, name)")
                .eq("company_id", company_id)
                .eq("user_id", user_id)
                .eq("is_active", True)
                .execute()
            )
        except Exception:
            return []
        rows = result.data or []
        for r in rows:
            dept = r.pop("departments", None)
            if dept:
                r["department_name"] = dept.get("name")
        return rows

    def get_department_head(self, company_id: str, department_id: str) -> dict | None:
        result = (
            self._db.table(self._table)
            .select("*")
            .eq("company_id", company_id)
            .eq("department_id", department_id)
            .eq("authority_type", "head")
            .eq("is_active", True)
            .limit(1)
            .maybe_single()
            .execute()
        )
        # maybe_single() returns None (not an object with .data) when zero rows
        # match - e.g. a department with no human head yet.
        return result.data if result else None

    def create(self, record: dict) -> dict | None:
        result = self._db.table(self._table).insert(record).execute()
        return result.data[0] if result.data else None

    def list_for_company(self, company_id: str) -> list[dict]:
        try:
            result = (
                self._db.table(self._table)
                .select("*, departments(name), users_profile(email, first_name, last_name)")
                .eq("company_id", company_id)
                .eq("is_active", True)
                .execute()
            )
        except Exception:
            return []
        rows = result.data or []
        for r in rows:
            dept = r.pop("departments", None) or {}
            profile = r.pop("users_profile", None) or {}
            r["department_name"] = dept.get("name")
            r["email"] = profile.get("email")
            r["first_name"] = profile.get("first_name")
            r["last_name"] = profile.get("last_name")
        return rows
