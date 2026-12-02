"""Routine storage: every read and write of routines and their runs, and nothing else."""
from __future__ import annotations

from datetime import datetime

from app.core.logger import get_logger

log = get_logger(__name__)

_FIELDS = ("id,company_id,title,brief,team,cadence,weekday,month_day,run_at,timezone,status,"
           "next_run_at,last_run_at,failures,last_error,created_at,updated_at")


class RoutineLimitReached(Exception):
    """The company already has as many live routines as it may."""


class RoutineRepository:
    def __init__(self, db=None):
        if db is None:
            from app.db.client import supabase as db
        self._db = db

    # ── routines ─────────────────────────────────────────────────────────────

    def create(self, *, company_id: str, title: str, brief: str, team: str | None,
               cadence: str, weekday: int | None, month_day: int | None, run_at: str,
               timezone: str, next_run_at: datetime, created_by: str | None,
               max_active: int, status: str = "pending") -> dict:
        """Insert one routine through the capped RPC; raises RoutineLimitReached at the cap."""
        try:
            rows = self._db.rpc("create_routine", {
                "p_company_id": company_id, "p_title": title, "p_brief": brief,
                "p_team": team, "p_cadence": cadence, "p_weekday": weekday,
                "p_month_day": month_day, "p_run_at": run_at, "p_timezone": timezone,
                "p_next": next_run_at.isoformat(), "p_created_by": created_by,
                "p_max_active": max_active, "p_status": status}).execute().data or []
        except Exception as e:
            if "Routine limit reached" in str(e):
                raise RoutineLimitReached() from None
            raise
        if not rows:
            raise RuntimeError("Routine was not saved.")
        return rows[0]

    def list_for_company(self, company_id: str, *, live_only: bool = True) -> list[dict]:
        query = self._db.table("routines").select(_FIELDS).eq("company_id", company_id)
        if live_only:
            query = query.in_("status", ["pending", "active", "paused", "failed"])
        return query.order("created_at").execute().data or []

    def get(self, company_id: str, routine_id: str) -> dict | None:
        rows = (self._db.table("routines").select(_FIELDS).eq("company_id", company_id)
                .eq("id", routine_id).limit(1).execute().data or [])
        return rows[0] if rows else None

    def find_live_by_title(self, company_id: str, title: str) -> dict | None:
        wanted = " ".join((title or "").split()).casefold()
        return next((r for r in self.list_for_company(company_id)
                     if r.get("status") in ("pending", "active", "paused")
                     and " ".join((r.get("title") or "").split()).casefold() == wanted), None)

    def status_of(self, routine_id: str) -> str | None:
        """The routine's status right now; a run asks before anything it made goes out."""
        rows = (self._db.table("routines").select("status").eq("id", routine_id)
                .limit(1).execute().data or [])
        return rows[0].get("status") if rows else None

    def update(self, company_id: str, routine_id: str, fields: dict) -> dict | None:
        """Change a routine of this company only; a run in flight keeps the new status on finish."""
        rows = (self._db.table("routines")
                .update({**fields, "updated_at": datetime.utcnow().isoformat()})
                .eq("company_id", company_id).eq("id", routine_id).execute().data or [])
        return rows[0] if rows else None

    # ── the queue ────────────────────────────────────────────────────────────

    def claim_due(self, lease_seconds: int) -> dict | None:
        """One due routine with a fresh lease, or None when nothing is due."""
        rows = self._db.rpc("claim_due_routine", {"p_lease_seconds": lease_seconds}).execute().data or []
        return rows[0] if rows else None

    def extend_lease(self, routine_id: str, token: str, lease_seconds: int) -> bool:
        return bool(self._db.rpc("extend_routine_lease", {
            "p_id": routine_id, "p_token": token, "p_lease_seconds": lease_seconds}).execute().data)

    def finish(self, routine_id: str, token: str, next_run_at: datetime, ok: bool,
               error: str = "") -> bool:
        """Advance the schedule and release the lease; False when the lease was already lost."""
        return bool(self._db.rpc("finish_routine", {
            "p_id": routine_id, "p_token": token, "p_next": next_run_at.isoformat(),
            "p_ok": ok, "p_error": error or None}).execute().data)

    # ── runs ─────────────────────────────────────────────────────────────────

    def start_run(self, routine: dict, scheduled_for: str, worker: str) -> dict | None:
        """Record that this occurrence is running; None when another worker already ran it."""
        try:
            rows = self._db.table("routine_runs").insert({
                "routine_id": routine["id"], "company_id": routine["company_id"],
                "scheduled_for": scheduled_for, "worker": worker}).execute().data or []
        except Exception as e:
            if "duplicate" in str(e).lower() or "23505" in str(e):
                return None
            raise
        return rows[0] if rows else None

    def finish_run(self, run_id: str, *, status: str, summary: str = "",
                   needs_founder: str = "", held: list | None = None,
                   went_out: list | None = None) -> None:
        self._db.table("routine_runs").update({
            "status": status, "summary": summary[:2000], "needs_founder": needs_founder[:500],
            "approvals": held or [], "went_out": went_out or [],
            "finished_at": datetime.utcnow().isoformat(),
        }).eq("id", run_id).execute()

    def latest_runs(self, company_id: str, scan: int = 200) -> dict[str, dict]:
        """Each routine's newest run, from one read of the company's recent runs."""
        rows = (self._db.table("routine_runs").select("*").eq("company_id", company_id)
                .order("started_at", desc=True).limit(scan).execute().data or [])
        latest: dict[str, dict] = {}
        for row in rows:
            latest.setdefault(str(row.get("routine_id")), row)
        return latest

    def runs_for(self, company_id: str, routine_id: str, limit: int = 10) -> list[dict]:
        return (self._db.table("routine_runs").select("*").eq("company_id", company_id)
                .eq("routine_id", routine_id).order("started_at", desc=True)
                .limit(limit).execute().data or [])
