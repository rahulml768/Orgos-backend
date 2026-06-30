from app.db.base_repository import BaseRepository


class CompanyRepository(BaseRepository):

    def __init__(self):
        super().__init__("companies")

    def get_by_owner(self, owner_id: str) -> list:
        return self.find_many(owner_id=owner_id)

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
