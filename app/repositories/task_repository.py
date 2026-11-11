from datetime import date, datetime, timezone
from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)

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

    def planning_tasks(self, company_id: str) -> list:
        rows = []
        for offset in range(0, 10000, 500):
            page = (self._db.table("tasks").select("id,title,priority,due_date,assigned_to,status")
                    .eq("company_id", company_id).in_("status", list(_OPEN_STATUSES))
                    .order("due_date").order("id").range(offset, offset + 499).execute()).data or []
            rows.extend(page)
            if len(page) < 500:
                return rows
        raise ValueError("More than 10,000 open tasks; narrow the backlog before planning a day.")

    def __init__(self):
        super().__init__("tasks")

    def get_open_assigned_tasks(self, company_id: str, limit: int = 500) -> list:
        """Every open task that has an owner, whether or not a workflow created it.

        The reminder pass used to read `get_open_workflow_tasks`, which filters on
        `workflow_run_id is not null` - so a task Alex created on his own could be a month
        overdue and its owner would never hear about it. That filter was inherited from
        where reminders were first built (inside the workflow feature), not from any reason
        a standalone task deserves less chasing. The proactive review creates exactly those
        tasks, which made it a machine for producing work nobody was ever reminded of.
        """
        try:
            rows = (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .in_("status", list(_OPEN_STATUSES))
                .not_.is_("assigned_to", "null")
                .order("created_at", desc=False)   # oldest first: most overdue first
                .limit(limit)
                .execute()
            ).data or []
        except Exception as e:
            log.warning(f"open assigned tasks unreadable: {e}")
            return []
        return [_with_display_status(r) for r in rows]

    def get_open_workflow_tasks(self, company_id: str, limit: int = 500) -> list:
        """Every open task a workflow is blocked on, filtered in the database.

        Monitoring used to read `get_by_company`, which returns the 100 newest tasks.
        Past a hundred tasks the oldest - exactly the ones most likely to be stuck -
        fell off the end, so reminders and AI cover silently stopped working for them.
        The fix is to ask for the right rows rather than slice the recent ones.
        """
        try:
            rows = (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .in_("status", list(_OPEN_STATUSES))
                .not_.is_("workflow_run_id", "null")
                .order("created_at", desc=False)   # oldest first: most overdue first
                .limit(limit)
                .execute()
            ).data or []
        except Exception as e:
            log.warning(f"get_open_workflow_tasks failed: {e}")
            return []
        return [_annotate(r) for r in rows]

    def open_task_counts_by_assignee(self, company_id: str) -> dict[str, int]:
        """How much open work each person already carries, for load-aware assignment."""
        try:
            rows = (
                self._db.table(self._table)
                .select("assigned_to")
                .eq("company_id", company_id)
                .in_("status", list(_OPEN_STATUSES))
                .limit(2000)
                .execute()
            ).data or []
        except Exception as e:
            log.warning(f"open_task_counts_by_assignee failed: {e}")
            return {}
        counts: dict[str, int] = {}
        for r in rows:
            uid = r.get("assigned_to")
            if uid:
                counts[uid] = counts.get(uid, 0) + 1
        return counts

    def get_by_company(self, company_id: str, status: str | None = None) -> list:
        # 'overdue' / 'completed' are display states - resolve to a real query.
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
        row = result.data[0]
        from app.services.company import activity_log
        role = ((row.get("output") or {}) if isinstance(row.get("output"), dict) else {}).get("role")
        activity_log.record(
            company_id, "task_created", actor_type="agent",
            actor_name=row.get("assigned_to") or row.get("created_by") or "Your team",
            entity_type="task", entity_id=row.get("id"), entity_title=row.get("title"),
            department_id=row.get("department_id"),
            metadata={"role": str(role).replace("_", " ")} if role else None,
        )
        return row

    def update(self, task_id: str, company_id: str, data: dict) -> dict | None:
        result = (
            self._db.table(self._table)
            .update(data)
            .eq("id", task_id)
            .eq("company_id", company_id)
            .execute()
        )
        row = result.data[0] if result.data else None
        if row and "status" in data:
            from app.services.company import activity_log
            status = str(data.get("status") or "")
            activity_log.record(
                company_id, "task_completed" if status in ("done", "completed") else "task_status_changed",
                actor_type="agent", actor_name=row.get("assigned_to") or row.get("created_by") or "Your team",
                entity_type="task", entity_id=task_id, entity_title=row.get("title"),
                department_id=row.get("department_id"), metadata={"to": status},
            )
        return row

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
          - overdue items (due_date passed, not completed) - highest priority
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
        # Count in the database, don't fetch. The old version pulled 100 whole task rows -
        # each carrying its `output` blob (the full deliverable text) plus a departments
        # join - purely to take len() of them. It was the slowest query in the chat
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
