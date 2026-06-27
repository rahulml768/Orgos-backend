from app.db.client import supabase
from app.core.logger import get_logger

log = get_logger(__name__)


class DashboardService:

    def get_dashboard(self, company_id: str) -> dict:
        departments = self._get_departments(company_id)
        pending_approvals = self._get_pending_approvals(company_id)
        recent_tasks = self._get_recent_tasks(company_id)
        ai_employees = self._count_ai_employees(company_id)

        active_departments = [d for d in departments if d.get("status") == "active"]

        stats = {
            "active_departments": len(active_departments),
            "ai_employees": ai_employees,
            "pending_approvals": len(pending_approvals),
            "tasks_in_progress": self._count_tasks_in_progress(company_id),
        }

        log.info(f"Dashboard loaded for company {company_id}: {len(departments)} depts, {ai_employees} employees")

        return {
            "stats": stats,
            "departments": departments,
            "pending_approvals": pending_approvals,
            "recent_tasks": recent_tasks,
        }

    def _get_departments(self, company_id: str) -> list:
        result = (
            supabase.table("departments")
            .select("*, department_employees(id)")
            .eq("company_id", company_id)
            .order("created_at")
            .execute()
        )
        departments = result.data or []
        for dept in departments:
            dept["employee_count"] = len(dept.pop("department_employees", []))
        return departments

    def _get_pending_approvals(self, company_id: str, limit: int = 5) -> list:
        result = (
            supabase.table("approvals")
            .select("*, departments(name)")
            .eq("company_id", company_id)
            .eq("status", "pending")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        approvals = result.data or []
        for approval in approvals:
            dept = approval.pop("departments", None)
            approval["department_name"] = dept["name"] if dept else None
        return approvals

    def _get_recent_tasks(self, company_id: str, limit: int = 5) -> list:
        result = (
            supabase.table("tasks")
            .select("*, departments(name)")
            .eq("company_id", company_id)
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        tasks = result.data or []
        for task in tasks:
            dept = task.pop("departments", None)
            task["department_name"] = dept["name"] if dept else None
        return tasks

    def _count_ai_employees(self, company_id: str) -> int:
        # Two-step: get dept IDs first, then count employees
        dept_result = (
            supabase.table("departments")
            .select("id")
            .eq("company_id", company_id)
            .execute()
        )
        dept_ids = [d["id"] for d in (dept_result.data or [])]
        if not dept_ids:
            return 0
        emp_result = (
            supabase.table("department_employees")
            .select("id")
            .in_("department_id", dept_ids)
            .eq("is_active", True)
            .execute()
        )
        return len(emp_result.data or [])

    def _count_tasks_in_progress(self, company_id: str) -> int:
        result = (
            supabase.table("tasks")
            .select("id")
            .eq("company_id", company_id)
            .eq("status", "in_progress")
            .execute()
        )
        return len(result.data or [])
