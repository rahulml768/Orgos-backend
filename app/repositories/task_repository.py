from datetime import date, datetime, timezone
from app.db.base_repository import BaseRepository

# Stored completed status (kept as 'done' for frontend compatibility; presented
# as "Completed" in the UI/agent layer).
_COMPLETED = "done"
_OPEN_STATUSES = ("pending", "in_progress")


def _is_overdue(row: dict) -> bool:
    due = row.get("due_date")
    if not due or row.get("status") not in _OPEN_STATUSES:
        return False
    try:
        d = date.fromisoformat(str(due)[:10])
        return d < datetime.now(timezone.utc).date()
    except Exception:
        return False


def _annotate(row: dict) -> dict:
    """Add derived fields the UI/agent care about: is_overdue + display_status."""
    overdue = _is_overdue(row)
    row["is_overdue"] = overdue
    raw = row.get("status")
    if overdue:
        row["display_status"] = "overdue"
    elif raw == _COMPLETED:
        row["display_status"] = "completed"
    else:
        row["display_status"] = raw
    return row


class TaskRepository(BaseRepository):

    def __init__(self):
        super().__init__("tasks")

    def get_by_company(self, company_id: str, status: str | None = None) -> list:
        # 'overdue' / 'completed' are display states — resolve to a real query.
        db_status = status
        overdue_only = False
        if status == "overdue":
            db_status = None
            overdue_only = True
        elif status == "completed":
            db_status = _COMPLETED

        query = (
            self._db.table(self._table)
            .select(
                "id, title, description, status, due_date, assigned_to, department_id, "
                "created_at, updated_at, thread_id, chat_session_id, source, workspace_status, "
                "output, workflow_run_id, estimated_minutes, used_ai_assistance, departments(name)"
            )
            .eq("company_id", company_id)
            .order("created_at", desc=True)
            .limit(100)
        )
        if db_status:
            query = query.eq("status", db_status)
        result = query.execute()
        rows = result.data or []
        for r in rows:
            dept = r.pop("departments", None)
            r["department_name"] = dept["name"] if dept else None
            _annotate(r)
        if overdue_only:
            rows = [r for r in rows if r["is_overdue"]]
        return rows

    def create(self, company_id: str, data: dict) -> dict:
        payload = {"company_id": company_id, **data}
        result = self._db.table(self._table).insert(payload).execute()
        return result.data[0]

    def update(self, task_id: str, company_id: str, data: dict) -> dict | None:
        result = (
            self._db.table(self._table)
            .update(data)
            .eq("id", task_id)
            .eq("company_id", company_id)
            .execute()
        )
        return result.data[0] if result.data else None

    def get_by_id(self, task_id: str, company_id: str) -> dict | None:
        result = (
            self._db.table(self._table)
            .select(
                "id, title, description, status, due_date, assigned_to, "
                "department_id, output, thread_id, chat_session_id, source, workspace_status, "
                "workflow_run_id, workflow_step_id, estimated_minutes, used_ai_assistance, "
                "created_at, updated_at, departments(name)"
            )
            .eq("id", task_id)
            .eq("company_id", company_id)
            .limit(1)
            .execute()
        )
        if not result.data:
            return None
        row = result.data[0]
        dept = row.pop("departments", None)
        row["department_name"] = dept["name"] if dept else None
        return _annotate(row)

    def list_workspaces(self, company_id: str, *, tab: str = "active") -> list[dict]:
        """Tasks that can appear in the Work hub (delegation output or open status)."""
        query = (
            self._db.table(self._table)
            .select(
                "id, title, description, status, due_date, assigned_to, department_id, "
                "created_at, updated_at, thread_id, chat_session_id, source, workspace_status, "
                "output, departments(name)"
            )
            .eq("company_id", company_id)
            .neq("workspace_status", "archived")
            .order("updated_at", desc=True)
            .limit(80)
        )
        if tab == "done":
            query = query.eq("workspace_status", "done")
        result = query.execute()
        rows = result.data or []
        enriched: list[dict] = []
        for r in rows:
            dept = r.pop("departments", None)
            r["department_name"] = dept["name"] if dept else None
            _annotate(r)
            output = r.get("output")
            has_output = isinstance(output, dict) and (
                output.get("deliverable") or output.get("assets") or output.get("delegations")
            )
            is_delegation = (r.get("source") or "") == "delegation" or bool(has_output)
            if tab == "all" or is_delegation or r.get("status") in _OPEN_STATUSES:
                enriched.append(r)
        return enriched

    def count_pending(self, company_id: str) -> int:
        result = (
            self._db.table(self._table)
            .select("id", count="exact")
            .eq("company_id", company_id)
            .in_("status", ["pending", "in_progress"])
            .execute()
        )
        return result.count or 0

    def get_overview(self, company_id: str, stale_days: int = 7) -> dict:
        """
        Analytics over internal task state for Alex's situational awareness:
          - counts by display status (pending / in_progress / completed / overdue / cancelled)
          - counts by department
          - overdue items (due_date passed, not completed) — highest priority
          - stale items (no due_date, pending/in_progress older than `stale_days`)
        """
        rows = self.get_by_company(company_id)
        by_status: dict[str, int] = {}
        by_department: dict[str, int] = {}
        overdue: list[dict] = []
        stale: list[dict] = []
        now = datetime.now(timezone.utc)
        today = now.date()

        for r in rows:
            disp = r.get("display_status", r.get("status", "unknown"))
            by_status[disp] = by_status.get(disp, 0) + 1

            dept = r.get("department_name") or "Unassigned"
            by_department[dept] = by_department.get(dept, 0) + 1

            if r.get("is_overdue"):
                try:
                    d = date.fromisoformat(str(r.get("due_date"))[:10])
                    days_over = (today - d).days
                except Exception:
                    days_over = 0
                overdue.append({
                    "id": r["id"],
                    "title": r.get("title"),
                    "department": dept,
                    "due_date": r.get("due_date"),
                    "days_overdue": days_over,
                })
            elif r.get("status") in _OPEN_STATUSES and not r.get("due_date"):
                created = r.get("created_at")
                if created:
                    try:
                        dt = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        age_days = (now - dt).days
                        if age_days >= stale_days:
                            stale.append({
                                "id": r["id"],
                                "title": r.get("title"),
                                "status": r.get("status"),
                                "department": dept,
                                "age_days": age_days,
                            })
                    except Exception:
                        pass

        overdue.sort(key=lambda x: x["days_overdue"], reverse=True)
        stale.sort(key=lambda x: x["age_days"], reverse=True)
        return {
            "total": len(rows),
            "by_status": by_status,
            "by_department": by_department,
            "overdue": overdue[:10],
            "overdue_count": len(overdue),
            "stale": stale[:10],
            "stale_threshold_days": stale_days,
        }

    def count_overdue(self, company_id: str) -> int:
        # Count in the database, don't fetch. The old version pulled 100 whole task rows —
        # each carrying its `output` blob (the full deliverable text) plus a departments
        # join — purely to take len() of them. It was the slowest query in the chat
        # snapshot and it capped the count at the 100 most recent tasks. Same definition
        # as _is_overdue: still open, and due before today.
        today = datetime.now(timezone.utc).date().isoformat()
        result = (
            self._db.table(self._table)
            .select("id", count="exact")
            .eq("company_id", company_id)
            .in_("status", list(_OPEN_STATUSES))
            .lt("due_date", today)
            .execute()
        )
        return result.count or 0
