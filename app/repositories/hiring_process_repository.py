from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class HiringProcessRepository(BaseRepository):
    """A hiring process = the ordered steps ONE company runs a candidate through."""

    def __init__(self):
        super().__init__("hiring_processes")

    def list_for_company(self, company_id: str, limit: int = 50) -> list:
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .order("is_default", desc=True)
                    .order("updated_at", desc=True)
                    .limit(limit).execute().data or [])
        except Exception as e:
            log.warning(f"Hiring process list failed: {e}")
            return []

    def create_process(self, data: dict) -> dict | None:
        try:
            res = self._db.table(self._table).insert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Hiring process create failed: {e}")
            return None

    def update_process(self, process_id: str, data: dict) -> dict | None:
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        try:
            res = self._db.table(self._table).update(data).eq("id", process_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Hiring process update failed: {e}")
            return None

    def clear_defaults(self, company_id: str, *, hire_type: str | None,
                       department_id: str | None, keep_id: str | None = None) -> None:
        """Drop the default flag from the row this one is about to replace.

        The unique index (migration 079) would otherwise reject the write, and it is the
        right way round: the database refuses two defaults, and this makes room for the
        new one rather than hoping there was never an old one.
        """
        try:
            q = (self._db.table(self._table).update({"is_default": False})
                 .eq("company_id", company_id).eq("is_default", True))
            q = q.eq("hire_type", hire_type) if hire_type else q.is_("hire_type", "null")
            q = (q.eq("department_id", department_id) if department_id
                 else q.is_("department_id", "null"))
            if keep_id:
                q = q.neq("id", keep_id)
            q.execute()
        except Exception as e:
            log.warning(f"Hiring process default clear failed: {e}")

    def find_default(self, company_id: str, *, hire_type: str | None = None,
                     department_id: str | None = None) -> dict | None:
        """The default process for this kind of hire, or the company-wide one.

        Specific beats general, and the ordering is done here rather than in SQL because
        "most specific match" is three queries' worth of COALESCE in PostgREST and one
        readable loop in Python.
        """
        rows = [r for r in self.list_for_company(company_id) if r.get("is_default")]
        if not rows:
            return None

        def score(row: dict) -> int:
            s = 0
            if department_id and row.get("department_id") == department_id:
                s += 2
            elif row.get("department_id"):
                return -1           # written for a different team - not a match at all
            if hire_type and row.get("hire_type") == hire_type:
                s += 1
            elif row.get("hire_type"):
                return -1           # written for a different track
            return s

        ranked = sorted(((score(r), r) for r in rows), key=lambda p: p[0], reverse=True)
        best_score, best = ranked[0]
        return best if best_score >= 0 else None
