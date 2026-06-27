from app.db.base_repository import BaseRepository


class DepartmentTemplateRepository(BaseRepository):

    def __init__(self):
        super().__init__("department_templates")

    def get_active_templates(self) -> list:
        result = (
            self._db.table(self._table)
            .select("*, department_template_employees(*), department_template_integrations(*)")
            .eq("is_active", True)
            .order("display_order")
            .execute()
        )
        return result.data or []

    def get_template_with_employees(self, template_id: str):
        result = (
            self._db.table(self._table)
            .select("*, department_template_employees(*)")
            .eq("id", template_id)
            .maybe_single()
            .execute()
        )
        return result.data
