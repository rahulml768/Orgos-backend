from app.db.base_repository import BaseRepository


class PermissionRepository(BaseRepository):

    def __init__(self):
        super().__init__("permissions")

    def list_all(self) -> list[dict]:
        result = self._db.table(self._table).select("id, slug, name, description").execute()
        return result.data or []

    def get_slugs_for_role(self, role_id: str) -> list[str]:
        try:
            result = (
                self._db.table("role_permissions")
                .select("permissions(slug)")
                .eq("role_id", role_id)
                .execute()
            )
            slugs: list[str] = []
            for row in result.data or []:
                perm = row.get("permissions")
                if perm and perm.get("slug"):
                    slugs.append(perm["slug"])
            return slugs
        except Exception:
            return []
