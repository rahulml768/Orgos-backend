from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class EntitlementRepository(BaseRepository):
    """Paid subscriptions behind hired external agents. Price is always user-set."""

    def __init__(self):
        super().__init__("agent_entitlements")

    def create_entitlement(self, data: dict) -> dict | None:
        try:
            res = self._db.table(self._table).insert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Entitlement create failed: {e}")
            return None

    def get_for_employee(self, employee_id: str) -> dict | None:
        try:
            res = (self._db.table(self._table).select("*")
                   .eq("employee_id", employee_id).maybe_single().execute())
            return res.data if res else None
        except Exception as e:
            log.warning(f"Entitlement get_for_employee failed: {e}")
            return None

    def list_for_company(self, company_id: str, status: str | None = None) -> list:
        try:
            q = self._db.table(self._table).select("*").eq("company_id", company_id)
            if status:
                q = q.eq("status", status)
            return q.order("created_at", desc=True).execute().data or []
        except Exception as e:
            log.warning(f"Entitlement list failed: {e}")
            return []

    def set_status(self, entitlement_id: str, status: str) -> dict | None:
        if status not in ("active", "paused", "cancelled"):
            return None
        patch: dict = {"status": status}
        now = datetime.now(timezone.utc).isoformat()
        if status == "paused":
            patch["paused_at"] = now
        elif status == "cancelled":
            patch["cancelled_at"] = now
        try:
            res = self._db.table(self._table).update(patch).eq("id", entitlement_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Entitlement set_status failed: {e}")
            return None
