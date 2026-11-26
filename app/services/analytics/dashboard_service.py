from app.db.client import supabase
from app.core.logger import get_logger

log = get_logger(__name__)


class DashboardService:

    def get_dashboard(self, company_id: str, *, rbac: dict | None = None, user_id: str | None = None) -> dict:
        # Independent reads, sent together rather than one after another - the dashboard's
        # first panel waited on all of them in a row.
        from concurrent.futures import ThreadPoolExecutor
        full = not rbac or rbac.get("is_full_access")
        scoped = None if full else list(rbac.get("department_ids") or [])
        with ThreadPoolExecutor(max_workers=5) as pool:
            f_departments = pool.submit(self._get_departments, company_id)
            f_approvals = pool.submit(self._get_pending_approvals, company_id)
            f_tasks = pool.submit(self._get_recent_tasks, company_id)
            f_employees = pool.submit(self._count_ai_employees, company_id)
            f_in_progress = pool.submit(self._count_tasks_in_progress, company_id, department_ids=scoped)
        departments = f_departments.result()
        pending_approvals = f_approvals.result()
        recent_tasks = f_tasks.result()
        ai_employees = f_employees.result()

        if rbac and not rbac.get("is_full_access"):
            allowed = set(rbac.get("department_ids") or [])
            allowed_str = {str(x) for x in allowed}
            departments = [d for d in departments if str(d.get("id")) in allowed_str]
            pending_approvals = [
                a for a in pending_approvals
                if a.get("department_id") and str(a.get("department_id")) in allowed_str
            ]
            recent_tasks = [
                t for t in recent_tasks
                if t.get("department_id") and str(t.get("department_id")) in allowed_str
            ]
            ai_employees = self._count_ai_employees(company_id, department_ids=list(allowed))

        active_departments = [d for d in departments if d.get("status") == "active"]

        stats = {
            "active_departments": len(active_departments),
            "ai_employees": ai_employees,
            "pending_approvals": len(pending_approvals),
            "tasks_in_progress": f_in_progress.result(),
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

    def _count_ai_employees(self, company_id: str, department_ids: list | None = None) -> int:
        if department_ids is not None:
            dept_ids = [str(d) for d in department_ids]
            if not dept_ids:
                return 0
        else:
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

    def _count_tasks_in_progress(self, company_id: str, department_ids: list | None = None) -> int:
        query = (
            supabase.table("tasks")
            .select("id")
            .eq("company_id", company_id)
            .eq("status", "in_progress")
        )
        if department_ids is not None:
            ids = [str(d) for d in department_ids]
            if not ids:
                return 0
            query = query.in_("department_id", ids)
        result = query.execute()
        return len(result.data or [])
