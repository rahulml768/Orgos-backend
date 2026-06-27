from __future__ import annotations

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class AuditRepository(BaseRepository):

    def __init__(self) -> None:
        super().__init__("action_audit_log")

    def insert(self, row: dict) -> dict | None:
        try:
            res = self._db.table(self._table).insert(row).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"audit insert failed: {e}")
            return None

    def list_for_company(
        self,
        company_id: str,
        *,
        workflow_run_id: str | None = None,
        entity_type: str | None = None,
        entity_id: str | None = None,
        limit: int = 100,
    ) -> list:
        try:
            q = (
                self._db.table(self._table)
                .select("*")
                .eq("company_id", company_id)
                .order("created_at", desc=True)
                .limit(min(limit, 200))
            )
            if workflow_run_id:
                q = q.eq("workflow_run_id", workflow_run_id)
            if entity_type:
                q = q.eq("entity_type", entity_type)
            if entity_id:
                q = q.eq("entity_id", entity_id)
            return q.execute().data or []
        except Exception as e:
            log.warning(f"audit list failed: {e}")
            return []

    def get_by_id(self, audit_id: str, company_id: str) -> dict | None:
        try:
            res = (
                self._db.table(self._table)
                .select("*")
                .eq("id", audit_id)
                .eq("company_id", company_id)
                .limit(1)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception:
            return None

    def mark_reversed(self, audit_id: str, company_id: str, reversal_id: str) -> dict | None:
        from datetime import datetime, timezone
        try:
            res = (
                self._db.table(self._table)
                .update({
                    "reversed_at": datetime.now(timezone.utc).isoformat(),
                    "reversed_by": reversal_id,
                })
                .eq("id", audit_id)
                .eq("company_id", company_id)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"audit mark_reversed failed: {e}")
            return None
