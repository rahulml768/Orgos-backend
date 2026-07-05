from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class RequisitionRepository(BaseRepository):
    """A requisition = one job the HR team is hiring for."""

    def __init__(self):
        super().__init__("requisitions")

    def create_req(self, data: dict) -> dict | None:
        try:
            res = self._db.table(self._table).insert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Requisition create failed: {e}")
            return None

    def list_for_company(self, company_id: str, status: str | None = None, limit: int = 50) -> list:
        try:
            q = self._db.table(self._table).select("*").eq("company_id", company_id)
            if status:
                q = q.eq("status", status)
            return q.order("created_at", desc=True).limit(limit).execute().data or []
        except Exception as e:
            log.warning(f"Requisition list failed: {e}")
            return []

    def set_status(self, req_id: str, status: str) -> dict | None:
        return self._patch(req_id, {"status": status})

    def attach_approval(self, req_id: str, approval_id: str) -> dict | None:
        return self._patch(req_id, {"approval_id": approval_id})

    def _patch(self, req_id: str, data: dict) -> dict | None:
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        try:
            res = self._db.table(self._table).update(data).eq("id", req_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Requisition patch failed: {e}")
            return None
