"""What a founder can do with routines: create, approve once, list, pause, resume, cancel - the rules, not the storage."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Callable

from app.services.routines import settings
from app.services.routines.cadence import Cadence, CadenceError
from app.services.routines.repository import RoutineLimitReached, RoutineRepository

START_NOTE = ("Once approved it runs on this schedule and publishes or sends what it makes "
              "without asking each time, until you pause or cancel it. Anything that spends "
              "money still asks.")


class RoutineError(ValueError):
    """A request about a routine that cannot be done as asked; the message says why."""


def view(row: dict) -> dict:
    """A routine as callers see it: its schedule in words, never its lease."""
    cad = cadence_of(row)
    return {
        "id": row.get("id"), "title": row.get("title"), "brief": row.get("brief"),
        "team": row.get("team"), "status": row.get("status"),
        "schedule": cad.describe() if cad else "",
        "cadence": row.get("cadence"), "weekday": row.get("weekday"),
        "month_day": row.get("month_day"), "run_at": str(row.get("run_at") or "")[:5],
        "timezone": row.get("timezone"), "next_run_at": row.get("next_run_at"),
        "last_run_at": row.get("last_run_at"), "last_error": row.get("last_error"),
    }


def run_brief(run: dict | None) -> dict | None:
    """A run as the routine list shows it: how it went, what it made, and counts of what went out."""
    if not run:
        return None
    from app.services.routines.release import failed_item
    went = run.get("went_out") or []
    return {"status": run.get("status"), "summary": run.get("summary") or "",
            "started_at": run.get("started_at"),
            "went_out": sum(1 for i in went if not failed_item(i)),
            "failed": sum(1 for i in went if failed_item(i)),
            "held": len(run.get("approvals") or [])}


def cadence_of(row: dict) -> Cadence | None:
    """The stored schedule as a Cadence, or None when the row cannot be read as one."""
    try:
        return Cadence.build(row.get("cadence"), str(row.get("run_at") or ""), row.get("timezone"),
                             weekday=row.get("weekday"), month_day=row.get("month_day"))
    except CadenceError:
        return None


class RoutineService:
    def __init__(self, repo: RoutineRepository | None = None,
                 clock: Callable[[], datetime] | None = None):
        self._repo = repo or RoutineRepository()
        self._now = clock or (lambda: datetime.now(timezone.utc))

    def create(self, company_id: str, *, title: str, brief: str, cadence: str, run_at: str,
               tz: str, weekday=None, month_day=None, team: str | None = None,
               created_by: str | None = None, approved: bool = False) -> dict:
        """Save a routine; it runs once approved - now when the creator may approve, else via Approvals."""
        title, brief = _clean(title), _clean_brief(brief)
        if not title or not brief:
            raise RoutineError("A routine needs a short title and what to do each time.")
        _within("The title", title, settings.TITLE_MAX)
        _within("What to do each time", brief, settings.BRIEF_MAX)
        existing = self._repo.find_live_by_title(company_id, title)
        if existing:
            return {**view(existing), "duplicate": True}
        try:
            cad = Cadence.build(cadence, run_at, tz, weekday=weekday, month_day=month_day)
        except CadenceError as e:
            raise RoutineError(str(e)) from None
        try:
            row = self._repo.create(
                company_id=company_id, title=title, brief=brief, team=_clean(team)[:60] or None,
                cadence=cad.kind, weekday=cad.weekday, month_day=cad.month_day,
                run_at=cad.run_at.strftime("%H:%M"), timezone=cad.timezone,
                next_run_at=cad.next_after(self._now()), created_by=created_by,
                max_active=settings.MAX_ACTIVE, status="active" if approved else "pending")
        except RoutineLimitReached:
            raise RoutineError(f"Up to {settings.MAX_ACTIVE} routines can be live at once; "
                               "cancel one first.") from None
        if approved:
            return view(row)
        return {**view(row), "approval_id": self._ask_to_start(company_id, row, cad)}

    def activate(self, company_id: str, routine_id: str) -> dict:
        """The one approval: a pending routine starts, its first run counted from now."""
        row = self._live(company_id, routine_id, allowed=("pending",))
        cad = cadence_of(row)
        if not cad:
            raise RoutineError("This routine's schedule cannot be read; create it again.")
        next_run = cad.next_after(self._now())
        started = self._repo.update(company_id, row["id"], {"status": "active",
                                                            "next_run_at": next_run.isoformat()}) or row
        return {"status": "routine_started", "routine": view(started),
                "message": f"Started. First run: {cad.local(next_run)}."}

    def decline(self, company_id: str, routine_id: str) -> dict:
        """The start approval was turned down: the routine never runs."""
        row = self._live(company_id, routine_id, allowed=("pending",))
        return view(self._repo.update(company_id, row["id"], {"status": "cancelled"}) or row)

    def _ask_to_start(self, company_id: str, row: dict, cad: Cadence) -> str | None:
        """Raise the routine's one approval; None when it could not be raised (the page can still start it)."""
        from app.services.workflow.approval_service import ApprovalService
        try:
            approval = ApprovalService().request_approval(
                company_id, f"Start routine: {row.get('title')}", "routine_start",   # the card shows the schedule itself
                {"routine_id": row.get("id"), "title": row.get("title"), "brief": row.get("brief"),
                 "team": row.get("team"), "schedule": cad.describe(), "note": START_NOTE,
                 "description": f"{row.get('brief')}\n\n{START_NOTE}"},   # what the approval card shows
                risk_level="medium", created_by="Alex")
        except Exception:
            approval = None
        return (approval or {}).get("id")

    def list(self, company_id: str) -> list[dict]:
        """Every live routine with its last run in brief, read in one query rather than one per routine."""
        last = self._repo.latest_runs(company_id)
        return [{**view(r), "last_run": run_brief(last.get(str(r.get("id"))))}
                for r in self._repo.list_for_company(company_id)]

    def pause(self, company_id: str, routine_id: str) -> dict:
        row = self._live(company_id, routine_id, allowed=("active",))
        return view(self._repo.update(company_id, row["id"], {"status": "paused"}) or row)

    def resume(self, company_id: str, routine_id: str) -> dict:
        """Back on schedule from now: runs missed while paused are not made up."""
        row = self._live(company_id, routine_id, allowed=("paused", "failed"))
        cad = cadence_of(row)
        if not cad:
            raise RoutineError("This routine's schedule cannot be read; create it again.")
        fields = {"status": "active", "failures": 0, "last_error": None, "lease_token": None,
                  "lease_until": None, "next_run_at": cad.next_after(self._now()).isoformat()}
        return view(self._repo.update(company_id, row["id"], fields) or row)

    def cancel(self, company_id: str, routine_id: str) -> dict:
        row = self._live(company_id, routine_id, allowed=("pending", "active", "paused", "failed"))
        return view(self._repo.update(company_id, row["id"], {"status": "cancelled"}) or row)

    def runs(self, company_id: str, routine_id: str, limit: int = 10) -> list[dict]:
        self._live(company_id, routine_id, allowed=("pending", "active", "paused", "failed", "cancelled"))
        return self._repo.runs_for(company_id, routine_id, max(1, min(limit, 50)))

    def _live(self, company_id: str, routine_id: str, *, allowed: tuple) -> dict:
        row = self._repo.get(company_id, routine_id) if routine_id else None
        if not row:
            raise RoutineError("No such routine in this workspace.")
        if row.get("status") not in allowed:
            raise RoutineError(f"This routine is {row.get('status')}; that cannot be done to it.")
        return row


def _clean(value) -> str:
    """One line: a title or a team name never carries line breaks."""
    return " ".join(str(value or "").split())


def _clean_brief(value) -> str:
    """The founder's layout kept - lines and bullets stay; only stray spaces and runs of blank lines go."""
    lines = [line.rstrip() for line in str(value or "").replace("\r\n", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _within(what: str, text: str, limit: int) -> None:
    """Too long is refused out loud; cutting it would silently drop part of the founder's instructions."""
    if len(text) > limit:
        raise RoutineError(f"{what} is {len(text):,} characters; the limit is {limit:,}. "
                           "Shorten it, or put the details in a document and name it here.")
