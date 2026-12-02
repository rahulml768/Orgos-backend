"""Alex's routine tool: tool arguments in, RoutineService calls out, a plain result back."""
from __future__ import annotations

from app.services.routines.service import RoutineError, RoutineService

ACTIONS = ("create", "list", "pause", "resume", "cancel")
DEFAULT_RUN_AT = "09:00"          # the founder named no time; a working-morning default, shown back to them

_CREATED_NOTE = ("Waiting for the founder's one approval in Approvals. Once approved it runs on "
                 "this schedule and publishes or sends what it makes without asking again, until "
                 "paused or cancelled; spending money still asks.")


def handle(company_id: str, args: dict, *, service: RoutineService | None = None,
           timezone_of=None) -> dict:
    """One tool call; a refusal comes back as {"error": why} for Alex to say, never raised."""
    service = service or RoutineService()
    action = str(args.get("action") or "list").strip().lower()
    try:
        if action == "list":
            return {"routines": service.list(company_id)}
        if action == "create":
            return _create(service, company_id, args, timezone_of or _company_timezone)
        if action in ("pause", "resume", "cancel"):
            routine = getattr(service, action)(company_id, _resolve(service, company_id, args))
            return {"routine": routine}
        return {"error": f"action must be one of: {', '.join(ACTIONS)}."}
    except RoutineError as e:
        return {"error": str(e)}


def _create(service: RoutineService, company_id: str, args: dict, timezone_of) -> dict:
    tz = str(args.get("timezone") or "").strip() or timezone_of(company_id) or "UTC"
    routine = service.create(
        company_id, title=args.get("title") or "", brief=args.get("brief") or "",
        cadence=args.get("cadence") or "", run_at=args.get("run_at") or DEFAULT_RUN_AT, tz=tz,
        weekday=args.get("weekday"), month_day=args.get("month_day"), team=args.get("team"))
    if routine.get("duplicate"):
        return {"routine": routine, "duplicate": True,
                "note": "A routine with this title already exists; nothing new was made."}
    return {"routine": routine, "note": _CREATED_NOTE,
            "time_was_assumed": not args.get("run_at")}


def _resolve(service: RoutineService, company_id: str, args: dict) -> str:
    """The routine meant: its id, else the one title that matches exactly, else the one that contains it."""
    if str(args.get("id") or "").strip():
        return str(args["id"]).strip()
    wanted = _norm(args.get("title"))
    if not wanted:
        raise RoutineError("Say which routine: its id from list, or its title.")
    live = service.list(company_id)
    matches = ([r for r in live if _norm(r.get("title")) == wanted]
               or [r for r in live if wanted in _norm(r.get("title"))])
    if len(matches) != 1:
        raise RoutineError("No single routine matches that title; list them and use the id.")
    return str(matches[0]["id"])


def _norm(value) -> str:
    return " ".join(str(value or "").split()).casefold()


def _company_timezone(company_id: str) -> str | None:
    from app.services.company.company_clock import company_timezone
    return company_timezone(company_id)
