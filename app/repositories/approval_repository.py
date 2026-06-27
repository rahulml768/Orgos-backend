from app.db.base_repository import BaseRepository


class ApprovalRepository(BaseRepository):

    def __init__(self):
        super().__init__("approvals")

    def get_by_company(self, company_id: str, status: str | None = None) -> list:
        query = (
            self._db.table(self._table)
            .select("id, title, type, status, payload, created_by, created_at, departments(name)")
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

    def review(self, approval_id: str, company_id: str, status: str, feedback: str = None) -> dict | None:
        from datetime import datetime, timezone
        data = {"status": status, "reviewed_at": datetime.now(timezone.utc).isoformat()}
        if feedback is not None:
            data["feedback"] = feedback
        result = (
            self._db.table(self._table)
            .update(data)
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
