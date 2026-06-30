from app.db.base_repository import BaseRepository


class DepartmentRepository(BaseRepository):

    def __init__(self):
        super().__init__("departments")

    def get_by_company(self, company_id: str) -> list:
        return self.find_many(company_id=company_id)

    def get_with_employees(self, department_id: str):
        result = (
            self._db.table(self._table)
            .select("*, department_employees(*)")
            .eq("id", department_id)
            .maybe_single()
            .execute()
        )
        return result.data


class DepartmentEmployeeRepository(BaseRepository):

    def __init__(self):
        super().__init__("department_employees")

    def get_by_department(self, department_id: str) -> list:
        return self.find_many(department_id=department_id)

    def get_active_employees(self, department_id: str) -> list:
        result = (
            self._db.table(self._table)
            .select("*")
            .eq("department_id", department_id)
            .eq("is_active", True)
            .execute()
        )
        return result.data or []

    def get_all_active_by_company(self, company_id: str) -> list:
        # Joins to departments so we can scope by company (department_employees has
        # no company_id column). Selects id/field/system_prompt too so callers can
        # resolve an agent by its title and build routing capability descriptions.
        result = (
            self._db.table(self._table)
            .select("id, name, role, field, system_prompt, department_id, "
                    "departments!inner(company_id, name)")
            .eq("departments.company_id", company_id)
            .eq("is_active", True)
            .execute()
        )
        return result.data or []
