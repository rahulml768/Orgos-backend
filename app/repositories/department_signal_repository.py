"""What each department noticed and what its director decided about it (migration 124)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.db.base_repository import BaseRepository

log = get_logger(__name__)


class SignalStoreMissing(RuntimeError):
    """Migration 124 has not been run. Callers must not wake anyone without a memory."""


def handled_subjects(rows: list[dict], now: datetime) -> set[str]:
    """Completed work stays done; fresh attempts hold a lease, failed/stale ones retry."""
    handled = set()
    for row in rows:
        try:
            at = datetime.fromisoformat(str(row.get("created_at") or "").replace("Z", "+00:00"))
            if not at.tzinfo:
                at = at.replace(tzinfo=timezone.utc)
        except ValueError:
            at = None
        if (row.get("outcome") in ("prepared", "proposed", "asked", "done")
                or (at and now - at < timedelta(minutes=30))):
            handled.update(str(i) for i in row.get("subject_ids") or [])
    return handled


class DepartmentSignalRepository(BaseRepository):

    def __init__(self):
        super().__init__("department_signals")

    def _run(self, query):
        try:
            return query.execute().data or []
        except Exception as e:
            if (getattr(e, "code", None) in ("42P01", "PGRST205")
                    or ("department_signals" in str(e) and any(s in str(e).lower()
                        for s in ("does not exist", "could not find the table", "schema cache")))):
                raise SignalStoreMissing("run migrations/124_department_signals.sql") from e
            raise

    def latest(self, company_id: str, department: str, kind: str, *,
               exclude_escalations: bool = False) -> dict | None:
        query = (self._db.table(self._table).select("*")
                 .eq("company_id", company_id).eq("department", department).eq("kind", kind))
        if exclude_escalations:
            query = query.neq("decision", "escalate")
        rows = self._run(query.order("created_at", desc=True).limit(1))
        return rows[0] if rows else None

    def recent_of_kind(self, company_id: str, department: str, kind: str,
                       limit: int = 4) -> list[dict]:
        """The last few runs of one job, newest first - to tell a wall from a bad day."""
        return self._run(self._db.table(self._table).select("*")
                         .eq("company_id", company_id).eq("department", department)
                         .eq("kind", kind).neq("decision", "escalate")
                         .order("created_at", desc=True).limit(limit))

    def count_since(self, company_id: str, department: str, since: datetime,
                    *, decision: str | None = None, kinds: tuple | list | None = None) -> int:
        q = (self._db.table(self._table).select("id,payload")
             .eq("company_id", company_id).eq("department", department)
             .gte("created_at", since.isoformat()))
        if decision:
            q = q.eq("decision", decision)
        if kinds:
            q = q.in_("kind", list(kinds))
        # A request to Alex raised in the same wake as the work is not a wake of its own.
        return sum(1 for r in self._run(q) if not (r.get("payload") or {}).get("beside"))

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

    def subjects(self, company_id: str, department: str, kind: str, days: int = 90,
                 *, now: datetime | None = None) -> set[str]:
        """Everything this department has already handled of one kind - the memory that
        makes a watcher's finding a thing done once."""
        rows = self._run(self._db.table(self._table).select("subject_ids,outcome,created_at")
                         .eq("company_id", company_id).eq("department", department)
                         .eq("kind", kind).gte("created_at", self.since(days).isoformat())
                         .order("created_at", desc=True).limit(500))
        return handled_subjects(rows, now or datetime.now(timezone.utc))

    def amend(self, signal_id: str, company_id: str, fields: dict) -> None:
        """What a decision turned into once its work ran: who was acted on, and how it went."""
        allowed = {k: v for k, v in fields.items()
                   if k in ("acted_on", "payload", "outcome", "outcome_note", "initiative_id")}
        try:
            self._db.table(self._table).update(allowed).eq("id", signal_id) \
                .eq("company_id", company_id).execute()
        except Exception as e:
            log.warning(f"signal {signal_id} not amended: {e}")

    def open_requests(self, company_id: str, days: int = 14) -> list[dict]:
        """What departments have taken to Alex and nobody has answered yet."""
        return self._run(self._db.table(self._table).select("*")
                         .eq("company_id", company_id).eq("decision", "escalate")
                         .is_("outcome", "null").gte("created_at", self.since(days).isoformat())
                         .order("created_at", desc=True).limit(10))

    def recent_work(self, company_id: str, days: int = 14,
                    department: str | None = None) -> list[dict]:
        """Decisions that put work in motion, newest first - what results are measured on."""
        q = (self._db.table(self._table).select("*")
             .eq("company_id", company_id).in_("decision", ["new", "existing"])
             .neq("kind", "INITIATIVE_STEP_RESULT")
             .gte("created_at", self.since(days).isoformat()))
        if department:
            q = q.eq("department", department)
        return self._run(q.order("created_at", desc=True).limit(20))

    def answered(self, company_id: str, department: str, kind: str,
                 days: int = 14) -> dict | None:
        """The latest escalation from this department that Alex has answered lately."""
        rows = self._run(self._db.table(self._table).select("*")
                         .eq("company_id", company_id).eq("department", department)
                         .eq("kind", kind).eq("decision", "escalate").eq("outcome", "answered")
                         .gte("created_at", self.since(days).isoformat())
                         .order("created_at", desc=True).limit(1))
        return rows[0] if rows else None

    def answers(self, company_id: str, department: str, days: int = 180,
                limit: int = 12) -> list[dict]:
        """Everything Alex has answered for this department lately, newest first - what
        the company has decided for it, which outlasts the week it was asked in."""
        return self._run(self._db.table(self._table).select("reason,outcome_note,created_at")
                         .eq("company_id", company_id).eq("department", department)
                         .eq("decision", "escalate").eq("outcome", "answered")
                         .gte("created_at", self.since(days).isoformat())
                         .order("created_at", desc=True).limit(limit))

    def answer(self, signal_id: str, company_id: str, answer: str) -> dict | None:
        """Alex's answer to an escalation. The director is due to look again at once, so
        the answer is acted on at the next tick rather than at their old recheck date.

        Only an open request is answered, and only once: answering one that waits on work
        restarts that work, and a second answer would run it twice."""
        now = datetime.now(timezone.utc).isoformat()
        rows = self._run(self._db.table(self._table)
                         .update({"outcome": "answered", "outcome_note": (answer or "")[:1000],
                                  "recheck_after": now})
                         .eq("id", signal_id).eq("company_id", company_id)
                         .eq("decision", "escalate").is_("outcome", "null"))
        return rows[0] if rows else None

    @staticmethod
    def since(days: float) -> datetime:
        return datetime.now(timezone.utc) - timedelta(days=days)
