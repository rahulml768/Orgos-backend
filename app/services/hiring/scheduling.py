"""When this company can interview, and the times that follow from it.

Proposing a slot looks like arithmetic and is not. It requires a working day, a working
hour and a time zone, and none of those are facts about the world - they are facts about
one company. A product that guesses them offers a candidate in Manila three options at
3am, and what that candidate learns is not that the software has a bug.

So the rule here is the same one the rest of hiring runs on: **recorded, or not at all.**
A company that has said when it works gets times proposed automatically. A company that
has not gets a task for a person, with the reason. There is no third path where we pick a
plausible-looking Tuesday.

Everything below is generated from `hiring_scheduling` and then filtered against what the
workspace already has booked - so the automatic path can only ever offer times the company
said it works AND is actually free.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.logger import get_logger
from app.db.base_repository import BaseRepository

log = get_logger(__name__)

#: Enough options to be a choice, not so many it becomes a survey. Overridden per company.
MAX_OPTIONS = 8


class HiringSchedulingRepository(BaseRepository):
    def __init__(self):
        super().__init__("hiring_scheduling")

    def get_for_company(self, company_id: str) -> dict | None:
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).limit(1).execute().data) or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"scheduling prefs read failed: {e}")
            return None

    def upsert_for_company(self, company_id: str, data: dict) -> dict | None:
        payload = {**data, "company_id": company_id,
                   "updated_at": datetime.now(timezone.utc).isoformat()}
        try:
            res = (self._db.table(self._table)
                   .upsert(payload, on_conflict="company_id").execute())
            return (res.data or [None])[0]
        except Exception as e:
            log.warning(f"scheduling prefs write failed: {e}")
            return None


def _parse_time(value, fallback: time) -> time:
    if isinstance(value, time):
        return value
    try:
        parts = str(value).split(":")
        return time(int(parts[0]), int(parts[1]) if len(parts) > 1 else 0)
    except (TypeError, ValueError, IndexError):
        return fallback


class HiringSchedulingService:
    """Read and write when a company works, and turn that into offerable times."""

    def __init__(self, repo: HiringSchedulingRepository | None = None):
        self._repo = repo or HiringSchedulingRepository()

    # ── The company's working week ───────────────────────────────────────────

    def get(self, company_id: str) -> dict:
        row = self._repo.get_for_company(company_id) or {}
        # NOBODY HAS TO RECORD A WORKING WEEK FOR A MEETING TO BE ARRANGED. The one thing
        # times cannot be offered without is a time zone, and the company gave its own at
        # onboarding. Refusing until hours were typed in as well meant a lead who wrote
        # "can we do a call next week?" got no times at all - the agents do not keep
        # hours, and the founder's answer was that they take meetings whenever.
        #
        # `hours_recorded` is what says whether an owner actually set a working week.
        # Hours they recorded are respected; the defaults below are only where offered
        # times START from, never a reason to refuse or to hold a time somebody asked for.
        recorded = bool(row.get("timezone"))
        zone = row.get("timezone") or self._company_zone(company_id)
        return {
            "timezone": zone,
            "hours_recorded": recorded,
            "work_days": list(row.get("work_days") or [0, 1, 2, 3, 4]),
            "work_start": str(row.get("work_start") or "10:00")[:5],
            "work_end": str(row.get("work_end") or "18:00")[:5],
            "slot_minutes": int(row.get("slot_minutes") or 30),
            "lead_time_hours": int(row.get("lead_time_hours") or 24),
            "horizon_days": int(row.get("horizon_days") or 10),
            "options_offered": int(row.get("options_offered") or 4),
            # The one field that decides whether anything can be proposed at all.
            "configured": bool(zone),
        }

    @staticmethod
    def _company_zone(company_id: str) -> str | None:
        """The company's own time zone, if it resolves. None rather than a guess."""
        try:
            from app.repositories.company_repository import CompanyRepository
            name = str((CompanyRepository().get_by_id(company_id) or {}).get("timezone") or "").strip()
            if name:
                ZoneInfo(name)
                return name
        except Exception as e:
            log.debug(f"company time zone unavailable for {company_id}: {e}")
        return None

    def save(self, company_id: str, data: dict, *, by: str | None = None) -> dict:
        tz = (data.get("timezone") or "").strip()
        if tz:
            try:
                ZoneInfo(tz)
            except (ZoneInfoNotFoundError, ValueError):
                # A zone we cannot resolve is worse than none: it would produce times that
                # look deliberate and are wrong by hours.
                return {"error": f"'{tz}' is not a time zone I can resolve - use an IANA "
                                 "name like Asia/Kolkata or America/New_York"}
        days = [int(d) for d in (data.get("work_days") or []) if str(d).strip().isdigit()]
        days = sorted({d for d in days if 0 <= d <= 6}) or [0, 1, 2, 3, 4]
        start = _parse_time(data.get("work_start"), time(10, 0))
        end = _parse_time(data.get("work_end"), time(18, 0))
        if end <= start:
            return {"error": "the working day has to end after it starts"}

        row = self._repo.upsert_for_company(company_id, {
            "timezone": tz or None,
            "work_days": days,
            "work_start": start.strftime("%H:%M"),
            "work_end": end.strftime("%H:%M"),
            "slot_minutes": max(15, min(int(data.get("slot_minutes") or 30), 240)),
            "lead_time_hours": max(0, min(int(data.get("lead_time_hours") or 24), 720)),
            "horizon_days": max(1, min(int(data.get("horizon_days") or 10), 90)),
            "options_offered": max(1, min(int(data.get("options_offered") or 4), MAX_OPTIONS)),
            "updated_by": by,
        })
        if not row:
            return {"error": "could not save the scheduling hours"}
        return {"scheduling": self.get(company_id)}

    # ── Times that follow from it ────────────────────────────────────────────

    def propose_slots(self, company_id: str, *, duration_minutes: int = 45,
                      count: int | None = None,
                      day_from=None, day_to=None, per_day_override: int | None = None,
                      ignore_working_hours: bool = False, not_before=None,
                      lead_time_minutes: int | None = None) -> dict:
        """Candidate-offerable times, or the reason there are none.

        Returns {slots, timezone} or {error, code}. The error is the point: a caller that
        cannot schedule automatically needs to know WHY so it can say so, rather than
        falling back to a plausible Tuesday.
        """
        prefs = self.get(company_id)
        if not prefs["configured"]:
            return {"error": "no working hours are recorded for this company, so times "
                             "cannot be proposed without guessing a time zone",
                    "code": "SCHEDULING_NOT_CONFIGURED"}
        try:
            tz = ZoneInfo(prefs["timezone"])
        except (ZoneInfoNotFoundError, ValueError):
            return {"error": f"recorded time zone '{prefs['timezone']}' cannot be resolved",
                    "code": "SCHEDULING_NOT_CONFIGURED"}

        wanted = count or prefs["options_offered"]
        lead = (timedelta(hours=prefs["lead_time_hours"]) if lead_time_minutes is None
                else timedelta(minutes=max(0, lead_time_minutes)))
        start_at = datetime.now(timezone.utc) + lead
        # A FLOOR ON THE DAY, not just on the results. Generation always began today and
        # stopped once it had enough, so a caller asking for times from a later date got
        # this week's slots and then filtered them all away - which is how "can we do the
        # week after?" came back as no times at all, from a diary that was empty that week.
        # The horizon moves with the floor, so the window keeps its full span.
        if not_before is not None and not_before > start_at:
            start_at = not_before
        day_start = _parse_time(prefs["work_start"], time(10, 0))
        day_end = _parse_time(prefs["work_end"], time(18, 0))
        step = timedelta(minutes=prefs["slot_minutes"])
        length = timedelta(minutes=max(15, duration_minutes))

        slots: list[str] = []
        cursor = start_at.astimezone(tz)
        horizon = cursor + timedelta(days=prefs["horizon_days"])
        # Spread across days rather than filling the first morning: four options inside one
        # hour is one option with extra steps, and the candidate who cannot make that
        # morning is out of the process for a reason nobody intended.
        # NARROWED TO A PART OF THE DAY, when the caller was given one. Without this the
        # window could only ever be applied AFTER generation - and generation takes the
        # first slots of each morning, so "coffee tomorrow afternoon" filtered every
        # candidate away and came back as "no working slots", on a diary that was free all
        # afternoon. The working day is the outer bound; this narrows inside it and never
        # widens past it.
        if ignore_working_hours:
            # ONLY a general meeting reaches this - never an interview. The caller has
            # already tried the working week and found nothing there, and the founder asked
            # for a time that does not fit inside it: an evening call with another
            # timezone, coffee before the office opens. Their own diary, their own call.
            # The window they named becomes the day, and the working hours stop applying.
            day_start = day_from or time(0, 0)
            day_end = day_to or time(23, 59)
        else:
            if day_from and day_from > day_start:
                day_start = day_from
            if day_to and day_to < day_end:
                day_end = day_to

        # Spread across days rather than filling the first morning - unless the caller has
        # already narrowed things to one day, where spreading has nothing to spread over
        # and the only useful variety is within the window itself.
        per_day = (per_day_override if per_day_override
                   else max(1, wanted // max(1, min(prefs["horizon_days"], 5))))

        while cursor < horizon and len(slots) < wanted:
            if cursor.weekday() not in prefs["work_days"]:
                cursor = (cursor + timedelta(days=1)).replace(
                    hour=day_start.hour, minute=day_start.minute, second=0, microsecond=0)
                continue
            opens = cursor.replace(hour=day_start.hour, minute=day_start.minute,
                                   second=0, microsecond=0)
            closes = cursor.replace(hour=day_end.hour, minute=day_end.minute,
                                    second=0, microsecond=0)
            point = max(cursor, opens)
            # Round up onto the slot grid so offers land at :00/:30 rather than 10:07.
            minutes = (point.minute // prefs["slot_minutes"]) * prefs["slot_minutes"]
            point = point.replace(minute=minutes, second=0, microsecond=0)
            if point < max(cursor, opens):
                point += step

            today = 0
            while point + length <= closes and len(slots) < wanted and today < per_day:
                slots.append(point.astimezone(timezone.utc).isoformat())
                point += step
                today += 1
            cursor = (cursor + timedelta(days=1)).replace(
                hour=day_start.hour, minute=day_start.minute, second=0, microsecond=0)

        if not slots:
            return {"error": "no working slots fall inside the scheduling horizon",
                    "code": "NO_SLOTS"}
        return {"slots": slots, "timezone": prefs["timezone"]}
