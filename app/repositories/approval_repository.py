from app.db.base_repository import BaseRepository

# Workspace detail renders decided approvals too, so the reviewer and the time they
# decided travel with every row - not just the pending ones' routing fields.
_WORKSPACE_FIELDS = (
    "id, title, type, status, payload, created_by, created_at, "
    "approval_stage, assigned_to_user_id, reviewed_by_user_id, reviewed_at, "
    "revision_number, department_id, risk_level, feedback, thread_id, task_id, "
    "departments(name)"
)


class ApprovalRepository(BaseRepository):

    def __init__(self):
        super().__init__("approvals")

    def get_by_company(self, company_id: str, status: str | None = None) -> list:
        query = (
            self._db.table(self._table)
            .select(
                "id, title, type, status, payload, created_by, created_at, "
                "approval_stage, assigned_to_user_id, reviewed_by_user_id, "
                "revision_number, department_id, risk_level, feedback, "
                "departments(name)"
            )
            .eq("company_id", company_id)
            .order("created_at", desc=True)
            .limit(100)
        )
        if status:
            query = query.eq("status", status)
        result = query.execute()
        rows = result.data or []
        for r in rows:
            dept = r.pop("departments", None)
            r["department_name"] = dept["name"] if dept else None
        return rows

    def for_routine_run(self, company_id: str, run_id: str) -> list:
        """The approvals one routine run raised, still pending; the stamp is set by request_approval."""
        return (self._db.table(self._table)
                .select("id, title, type, status, payload, approval_stage, risk_level, created_at")
                .eq("company_id", company_id).eq("status", "pending")
                .eq("payload->>routine_run", str(run_id))
                .order("created_at").limit(50).execute().data or [])

    def create(
        self,
        company_id: str,
        title: str,
        type: str,
        payload: dict,
        *,
        department_id: str | None = None,
        risk_level: str = "medium",
        created_by: str | None = None,
        expires_at: str | None = None,
    ) -> dict | None:
        record = {
            "company_id": company_id,
            "title": title,
            "type": type,
            "payload": payload,
            "status": "pending",
            "risk_level": risk_level,
        }
        if department_id:
            record["department_id"] = department_id
        if created_by:
            record["created_by"] = created_by
        # A shelf life, for the kinds of approval that have one. The column existed from the
        # start and nothing ever wrote it, so an approval gating a launch post stayed
        # actionable a month after the launch - and the dead rows are what made the live
        # ones unfindable. See ApprovalSLA.
        if expires_at:
            record["expires_at"] = expires_at
        try:
            result = self._db.table(self._table).insert(record).execute()
            return result.data[0] if result.data else None
        except Exception as e:
            from app.core.logger import get_logger
            get_logger(__name__).warning(f"Approval create failed: {e}")
            return None

    def get_by_id(self, approval_id: str, company_id: str) -> dict | None:
        result = (
            self._db.table(self._table)
            .select("*")
            .eq("id", approval_id)
            .eq("company_id", company_id)
            .limit(1)
            .execute()
        )
        return result.data[0] if result.data else None

    def review(
        self,
        approval_id: str,
        company_id: str,
        status: str,
        feedback: str = None,
        reviewer_id: str | None = None,
    ) -> dict | None:
        from datetime import datetime, timezone
        data = {"status": status, "reviewed_at": datetime.now(timezone.utc).isoformat()}
        if feedback is not None:
            data["feedback"] = feedback
        if reviewer_id:
            data["reviewed_by_user_id"] = reviewer_id
        result = (
            self._db.table(self._table)
            .update(data)
            .eq("id", approval_id)
            .eq("company_id", company_id)
            .execute()
        )
        return result.data[0] if result.data else None

    def update_routing(self, approval_id: str, company_id: str, fields: dict) -> dict | None:
        result = (
            self._db.table(self._table)
            .update(fields)
            .eq("id", approval_id)
            .eq("company_id", company_id)
            .execute()
        )
        return result.data[0] if result.data else None

    def count_pending(self, company_id: str) -> int:
        result = (
            self._db.table(self._table)
            .select("id", count="exact")
            .eq("company_id", company_id)
            .eq("status", "pending")
            .execute()
        )
        return result.count or 0

    def for_workspace(
        self,
        company_id: str,
        *,
        task_id: str | None = None,
        chat_session_id: str | None = None,
    ) -> list[dict]:
        rows: list[dict] = []
        seen: set[str] = set()
        if task_id:
            result = (
                self._db.table(self._table)
                .select(_WORKSPACE_FIELDS)
                .eq("company_id", company_id)
                .eq("task_id", task_id)
                .order("created_at", desc=True)
                .execute()
            )
            for r in result.data or []:
                rid = r.get("id")
                if rid and rid not in seen:
                    seen.add(rid)
                    dept = r.pop("departments", None)
                    r["department_name"] = dept["name"] if dept else None
                    rows.append(r)
        if chat_session_id:
            result = (
                self._db.table(self._table)
                .select(_WORKSPACE_FIELDS)
                .eq("company_id", company_id)
                .eq("thread_id", chat_session_id)
                .order("created_at", desc=True)
                .execute()
            )
            for r in result.data or []:
                rid = r.get("id")
                if rid and rid not in seen:
                    seen.add(rid)
                    dept = r.pop("departments", None)
                    r["department_name"] = dept["name"] if dept else None
                    rows.append(r)
        return rows

    def get_recent_rejections(self, company_id: str, thread_id: str = None, limit: int = 5) -> list:
        result = (
            self._db.table(self._table)
            .select("id, title, status, payload, created_at")
            .eq("company_id", company_id)
            .eq("status", "rejected")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        return result.data or []
