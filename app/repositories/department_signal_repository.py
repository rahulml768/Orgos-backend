"""What each department noticed and what its director decided about it (migration 124)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.db.base_repository import BaseRepository

log = get_logger(__name__)


class SignalStoreMissing(RuntimeError):
    """Migration 124 has not been run. Callers must not wake anyone without a memory."""


class DepartmentSignalRepository(BaseRepository):

    def __init__(self):
        super().__init__("department_signals")

    def _run(self, query):
        try:
            return query.execute().data or []
        except Exception as e:
            if "department_signals" in str(e):
                raise SignalStoreMissing("run migrations/124_department_signals.sql") from e
            raise

    def latest(self, company_id: str, department: str, kind: str) -> dict | None:
        rows = self._run(self._db.table(self._table).select("*")
                         .eq("company_id", company_id).eq("department", department)
                         .eq("kind", kind).order("created_at", desc=True).limit(1))
        return rows[0] if rows else None

    def count_since(self, company_id: str, department: str, since: datetime,
                    *, decision: str | None = None) -> int:
        q = (self._db.table(self._table).select("id")
             .eq("company_id", company_id).eq("department", department)
             .gte("created_at", since.isoformat()))
        if decision:
            q = q.eq("decision", decision)
        return len(self._run(q))

    def record(self, row: dict) -> dict | None:
        rows = self._run(self._db.table(self._table).insert(row))
        return rows[0] if rows else None

    def set_outcome(self, signal_id: str, company_id: str, outcome: str, note: str = "") -> None:
        try:
            self._db.table(self._table).update(
                {"outcome": outcome, "outcome_note": (note or "")[:1000] or None}
            ).eq("id", signal_id).eq("company_id", company_id).execute()
        except Exception as e:
            log.warning(f"signal outcome not saved for {signal_id}: {e}")

    @staticmethod
    def since(days: float) -> datetime:
        return datetime.now(timezone.utc) - timedelta(days=days)
