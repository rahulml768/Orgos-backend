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

    # ── Careers page (public) ────────────────────────────────────────────────
    # A published requisition is readable by anyone, so these are the only two reads
    # that must never fall back to "all requisitions" - a missing published_at filter
    # here would put every draft job on the company's website.

    def list_published(self, company_id: str, limit: int = 50) -> list:
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .not_.is_("published_at", "null")
                    .order("published_at", desc=True)
                    .limit(limit).execute().data or [])
        except Exception as e:
            log.warning(f"Published requisition list failed: {e}")
            return []

    def get_by_slug(self, company_id: str, slug: str, *, published_only: bool = True) -> dict | None:
        try:
            q = (self._db.table(self._table).select("*")
                 .eq("company_id", company_id).ilike("public_slug", (slug or "").strip()))
            if published_only:
                q = q.not_.is_("published_at", "null")
            rows = q.limit(1).execute().data or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"Requisition slug lookup failed: {e}")
            return None

    def set_public(self, req_id: str, data: dict) -> dict | None:
        return self._patch(req_id, data)

    def attach_approval(self, req_id: str, approval_id: str) -> dict | None:
        return self._patch(req_id, {"approval_id": approval_id})

    def set_hire_track(self, req_id: str, hire_type: str, role_spec: dict) -> dict | None:
        """The track, written together with the record of who chose it - one write, so a
        confirmed track can never end up without the words behind it."""
        return self._patch(req_id, {"hire_type": hire_type, "role_spec": role_spec})

    def _patch(self, req_id: str, data: dict) -> dict | None:
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        try:
            res = self._db.table(self._table).update(data).eq("id", req_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Requisition patch failed: {e}")
            return None
