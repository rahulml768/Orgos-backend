from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)

_OPEN_STATUSES = ("new", "qualified", "contacted")


class LeadRepository(BaseRepository):
    """Inbound leads - the handoff point between marketing and sales."""

    def __init__(self):
        super().__init__("leads")

    def capture(self, company_id: str, data: dict) -> dict | None:
        """Record a lead. A repeat submission from the same email updates the existing
        row rather than creating a second one - the same person filling a second form
        is more context about one lead, not two leads."""
        email = (data.get("email") or "").strip().lower() or None
        record = {k: v for k, v in {
            "company_id": company_id,
            "email": email,
            "name": (data.get("name") or "").strip() or None,
            "phone": (data.get("phone") or "").strip() or None,
            "company_name": (data.get("company_name") or "").strip() or None,
            "message": (data.get("message") or "").strip() or None,
            "source": (data.get("source") or "form").strip(),
            "source_detail": (data.get("source_detail") or "").strip() or None,
            "utm": data.get("utm") or {},
        }.items() if v is not None}

        try:
            if email:
                existing = self.find_by_email(company_id, email)
                if existing:
                    # Keep the earliest capture time; fill blanks, don't wipe good data
                    # with a later form that asked for less.
                    patch = {k: v for k, v in record.items()
                             if k not in ("company_id",) and (v or not existing.get(k))}
                    return self.update(existing["id"], company_id, patch)
            result = self._db.table(self._table).insert(record).execute()
            return result.data[0] if result.data else None
        except Exception as e:
            log.warning(f"lead capture failed: {e}")
            return None

    def find_by_email(self, company_id: str, email: str) -> dict | None:
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .ilike("email", (email or "").strip())
                    .limit(1).execute()).data or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"lead lookup failed: {e}")
            return None

    def list_for_company(self, company_id: str, *, status: str | None = None,
                         limit: int = 200) -> list:
        try:
            q = (self._db.table(self._table).select("*")
                 .eq("company_id", company_id)
                 .order("captured_at", desc=True).limit(limit))
            if status == "open":
                q = q.in_("status", list(_OPEN_STATUSES))
            elif status:
                q = q.eq("status", status)
            return q.execute().data or []
        except Exception as e:
            log.warning(f"lead list failed: {e}")
            return []

    def update(self, lead_id: str, company_id: str, data: dict) -> dict | None:
        data = {**data, "updated_at": datetime.now(timezone.utc).isoformat()}
        try:
            r = (self._db.table(self._table).update(data)
                 .eq("id", lead_id).eq("company_id", company_id).execute())
            return r.data[0] if r.data else None
        except Exception as e:
            log.warning(f"lead update failed: {e}")
            return None

    def counts_by_status(self, company_id: str) -> dict:
        out: dict[str, int] = {}
        for row in self.list_for_company(company_id, limit=1000):
            s = row.get("status") or "new"
            out[s] = out.get(s, 0) + 1
        return out
