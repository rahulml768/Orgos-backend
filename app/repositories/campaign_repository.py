from datetime import datetime, timezone
from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class CampaignRepository(BaseRepository):
    """Live paid campaigns + their safety guardrails."""

    def __init__(self):
        super().__init__("campaigns")

    def create(
        self, company_id: str, name: str, *, platform: str | None = None,
        objective: str | None = None, budget: float | None = None,
        guardrails: dict | None = None, department_id: str | None = None,
        created_by: str | None = None, external_ref: str | None = None,
        status: str = "active",
    ) -> dict | None:
        record = {
            "company_id": company_id, "name": name, "status": status,
            "guardrails": guardrails or {},
        }
        for k, v in (("platform", platform), ("objective", objective), ("budget", budget),
                     ("department_id", department_id), ("created_by", created_by),
                     ("external_ref", external_ref)):
            if v is not None:
                record[k] = v
        try:
            r = self._db.table(self._table).insert(record).execute()
            return r.data[0] if r.data else None
        except Exception as e:
            log.warning(f"campaign create failed: {e}")
            return None

    def get_active(self, company_id: str | None = None) -> list:
        try:
            q = self._db.table(self._table).select("*").eq("status", "active")
            if company_id:
                q = q.eq("company_id", company_id)
            return q.execute().data or []
        except Exception as e:
            log.warning(f"campaign get_active failed: {e}")
            return []

    def list_for_company(self, company_id: str, *, status: str | None = None) -> list:
        try:
            q = self._db.table(self._table).select("*").eq("company_id", company_id)
            if status:
                q = q.eq("status", status)
            return q.order("updated_at", desc=True).execute().data or []
        except Exception as e:
            log.warning(f"campaign list_for_company failed: {e}")
            return []

    def find_by_name(self, company_id: str, name: str, *, active_only: bool = True) -> dict | None:
        needle = (name or "").strip().lower()
        if not needle:
            return None
        rows = self.get_active(company_id) if active_only else self.list_for_company(company_id)
        for row in rows:
            if needle in (row.get("name") or "").lower():
                return row
        return None

    def set_external_ref(self, campaign_id: str, company_id: str, external_ref: str) -> dict | None:
        return self._update(campaign_id, company_id, {"external_ref": external_ref})

    def set_guardrails(self, campaign_id: str, company_id: str, guardrails: dict) -> dict | None:
        return self._update(campaign_id, company_id, {"guardrails": guardrails})

    def record_metrics(self, campaign_id: str, company_id: str, metrics: dict) -> dict | None:
        return self._update(campaign_id, company_id, {"last_metrics": metrics})

    def pause(self, campaign_id: str, company_id: str, reason: str) -> dict | None:
        return self._update(campaign_id, company_id, {
            "status": "paused", "pause_reason": reason,
            "paused_at": datetime.now(timezone.utc).isoformat(),
        })

    def _update(self, campaign_id: str, company_id: str, data: dict) -> dict | None:
        data = {**data, "updated_at": datetime.now(timezone.utc).isoformat()}
        try:
            r = (self._db.table(self._table).update(data)
                 .eq("id", campaign_id).eq("company_id", company_id).execute())
            return r.data[0] if r.data else None
        except Exception as e:
            log.warning(f"campaign update failed: {e}")
            return None
