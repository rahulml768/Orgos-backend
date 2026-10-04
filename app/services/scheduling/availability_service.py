"""When this company can meet anybody - not only a candidate.

The rules were already right and already general; they were only ever CALLED from hiring.
`HiringSchedulingService.propose_slots` reads a working week - time zone, days, hours, lead
time, horizon - and none of that is a fact about recruiting. This asks the same question
without a requisition in the room.

THE RULE IT INHERITS is the one worth keeping: **recorded, or not at all.** A company that
has said when it works gets times proposed. A company that has not gets an error saying so,
and the caller has to ask. There is no third path where a plausible-looking Tuesday gets
offered to somebody, because the cost of being wrong lands on a real person's morning and
looks deliberate when it does.

WHY THE BUSY CHECK LIVES HERE TOO. Two callers now need "is this time actually free" -
interview invites and Alex - and two copies of that answer drift. The interview flow had
the only copy and it had been reading the wrong column for long enough that it had never
once removed a time; a second copy written from the same misunderstanding is the obvious
next version of that bug. So there is one, here, and hiring calls it.

SYNCHRONOUS ON PURPOSE. Every caller is sync - a request handler, an Alex tool, the invite
service - and the one async thing underneath (`busy_windows`) already carries its own
wrapper for being called from inside a running loop. Making this async would push that
problem outward to three places that do not otherwise have it.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, time, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: EVERY candidate time in the window is generated, then the busy ones are removed.
#
# Generation used to stop at `count * 12` (capped at 40), walking each day from its start -
# so the candidate pool was the FRONT of the window. Measured live: asked for one 90-minute
# block on a Monday busy 11:00-16:00, the twelve candidates ran 10:00-15:30, every one
# overlapped, and the answer was "nothing free" with 16:00-18:00 open. Focus time jumped to
# Tuesday and a weekly series booked nothing. A limit applied before the busy filter can
# only ever hide free time; this bound is just a safety ceiling on the grid itself.
MAX_CANDIDATES = 1500
#: Grid points one day can hold (24 hours of 15-minute steps).
PER_DAY_ALL = 96


def _parse(value) -> datetime | None:
    """A time, always timezone-aware.

    The `if not tzinfo` is not belt-and-braces - it is the common case. `earliest` and
    `latest` arrive as bare dates ("2026-08-18"), because that is what a model asked for a
    date returns, and `fromisoformat` gives those back naive. Comparing one of those to an
    aware slot raises, so a plain date - the most ordinary input this takes - crashed the
    whole call rather than filtering anything.
    """
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _iso_in(dt: datetime, zone) -> str:
    """Clock time in the company's zone, with that offset on the string.

    UTC `04:30Z` is 10:00 in Asia/Kolkata. Quoting the UTC clock as IST is how a
    morning focus block was read back as 4:30am.
    """
    return dt.astimezone(zone).isoformat()


MAX_BLOCK_MINUTES = 480


def too_long_block(minutes) -> dict | None:
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        return {"error": "Duration must be 15-480 minutes.", "code": "INVALID_WINDOW"}
    if minutes > MAX_BLOCK_MINUTES:
        return {"error": f"Blocks cannot exceed 8 hours ({MAX_BLOCK_MINUTES} minutes). "
                         "Split or shorten the request.",
                "code": "TOO_LONG", "max_minutes": MAX_BLOCK_MINUTES}
    if minutes < 15:
        return {"error": "Duration must be 15-480 minutes.", "code": "INVALID_WINDOW"}
    return None


_SPOKEN_HOURS = re.compile(r"\b(\d{1,2})\s*(?:hours?|hrs?|h|ghante)\b", re.I)


def spoken_block_minutes(message: str) -> int | None:
    """The longest hour-block the founder named, so a 12h ask cannot hide as 480."""
    found = []
    for match in _SPOKEN_HOURS.finditer(message or ""):
        hours = int(match.group(1))
        if 1 <= hours <= 24:
            found.append(hours * 60)
    return max(found) if found else None


def effective_block_minutes(args, message="") -> int:
    try:
        given = int((args or {}).get("duration_minutes") or 0)
    except (TypeError, ValueError):
        given = 0
    return max(given, spoken_block_minutes(message) or 0)


_CLOCK = re.compile(
    r"\b\d{1,2}\s*[:.]\s*\d{2}\b"
    r"|\b\d{1,2}\s*(?:am|pm)\b"
    r"|\b\d{1,2}\s*baje\b",
    re.I,
)
_MORNING = re.compile(r"\b(subah|morning)\b", re.I)
_EVENING = re.compile(r"\b(shaam|evening|saanjh)\b", re.I)
_TOMORROW = re.compile(r"\b(kal|tomorrow)\b", re.I)
_TODAY = re.compile(r"\b(aaj|today)\b", re.I)


def focus_anchor(message: str, prefs: dict, now=None) -> str | None:
    """Working-hours start for 'kal'/'subah' when they did not name a clock time.

    The model otherwise invents 04:30 as 'morning'. That is not this company's morning.
    """
    msg = message or ""
    if _CLOCK.search(msg):
        return None
    if not (_MORNING.search(msg) or _TOMORROW.search(msg) or _TODAY.search(msg)):
        return None
    tz_name = (prefs or {}).get("timezone")
    if not tz_name:
        return None
    from zoneinfo import ZoneInfo
    try:
        zone = ZoneInfo(tz_name)
    except Exception:
        return None
    work_start = time.fromisoformat(str(prefs.get("work_start") or "10:00")[:5])
    work_end = time.fromisoformat(str(prefs.get("work_end") or "18:00")[:5])
    if _EVENING.search(msg):
        hour = max(work_start.hour, work_end.hour - 2)
        work_start = time(hour, 0)
    work_days = prefs.get("work_days") or [0, 1, 2, 3, 4]
    local = (now or datetime.now(timezone.utc)).astimezone(zone)
    day = local.date() + timedelta(days=1) if _TOMORROW.search(msg) else local.date()
    for _ in range(8):
        point = datetime.combine(day, work_start, zone)
        if point.weekday() in work_days:
            if not _TOMORROW.search(msg) and point <= local:
                day += timedelta(days=1)
                continue
            return point.isoformat()
        day += timedelta(days=1)
    return None


_WEEKDAY_NAME = (
    (re.compile(r"\b(sunday|ravivaar|ravivar|raviwar|etwar|itvaar|itvar)\b", re.I), 6),
    (re.compile(r"\b(saturday|shanivaar|shanivar)\b", re.I), 5),
    (re.compile(r"\b(friday|shukravaar|shukravar|shukrawar)\b", re.I), 4),
    (re.compile(r"\b(thursday|guruvaar|guruvar|virvaar)\b", re.I), 3),
    (re.compile(r"\b(wednesday|budhvaar|budhvar)\b", re.I), 2),
    (re.compile(r"\b(tuesday|mangalvaar|mangalvar)\b", re.I), 1),
    (re.compile(r"\b(monday|somvaar|somvar)\b", re.I), 0),
)
_WEEKEND = re.compile(r"\bweekend\b|\bhafta ke end\b", re.I)
_PARSO = re.compile(r"\bparso\b|day after tomorrow", re.I)


def spoken_calendar_day(message: str, prefs: dict | None = None, now=None) -> str | None:
    """The company-local YYYY-MM-DD named in the message (Sunday, kal, parso, …).

    Slot search used to walk the working-week horizon when the model omitted `date`,
    so 'is Sunday ko slot' came back as NO_SLOTS instead of outside the working week.
    """
    tz_name = (prefs or {}).get("timezone") or "UTC"
    from zoneinfo import ZoneInfo
    try:
        zone = ZoneInfo(tz_name)
    except Exception:
        zone = timezone.utc
    local = (now or datetime.now(timezone.utc)).astimezone(zone)
    today = local.date()
    msg = message or ""
    iso = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", msg)
    if iso:
        return iso.group(1)
    for pattern, weekday in _WEEKDAY_NAME:
        if pattern.search(msg):
            delta = (weekday - today.weekday()) % 7
            return (today + timedelta(days=delta)).isoformat()
    if _WEEKEND.search(msg):
        for add in range(8):
            candidate = today + timedelta(days=add)
            if candidate.weekday() in {5, 6}:
                return candidate.isoformat()
    if _PARSO.search(msg):
        return (today + timedelta(days=2)).isoformat()
    if _TOMORROW.search(msg):
        return (today + timedelta(days=1)).isoformat()
    if _TODAY.search(msg):
        return today.isoformat()
    return None


def _time_of(when):
    """The clock time from a timestamp, or None when it carries only a date.

    Midnight is treated as "no time given": nobody asks for a meeting at 00:00, and reading
    it as one turns "tomorrow" into a request for the small hours.
    """
    if not when or (when.hour == 0 and when.minute == 0):
        return None
    return when.time()


class AvailabilityService:

    def __init__(self, prefs=None):
        from app.services.hiring.scheduling import HiringSchedulingService

        self._prefs = prefs or HiringSchedulingService()

    def check_window(self, company_id: str, *, starts_at: str, ends_at: str) -> dict:
        """Check an exact interval without booking or contacting anyone."""
        start, end = _parse(starts_at), _parse(ends_at)
        # A guessed UTC offset is unsafe for an exact conflict check.
        try:
            explicit_zone = all(datetime.fromisoformat(str(value).replace("Z", "+00:00")).tzinfo
                                for value in (starts_at, ends_at))
        except (TypeError, ValueError):
            explicit_zone = False
        if not start or not end or not explicit_zone or end <= start:
            return {"error": "Provide starts_at and ends_at with timezone offsets; end must follow start.",
                    "code": "INVALID_WINDOW"}
        if end - start > timedelta(days=7):
            return {"error": "Check at most seven days at a time.", "code": "INVALID_WINDOW"}
        tz_name = None
        try:
            tz_name = (self._prefs.get(company_id) or {}).get("timezone")
        except Exception:
            tz_name = None
        try:
            from zoneinfo import ZoneInfo
            zone = ZoneInfo(tz_name) if tz_name else timezone.utc
        except Exception:
            zone = timezone.utc
        blocks, partial = self.busy_blocks(company_id, start, end, timedelta(minutes=30))
        conflicts = [{"starts_at": _iso_in(a, zone), "ends_at": _iso_in(b, zone)}
                     for a, b in sorted(set(blocks)) if start < b and a < end]
        past = start < datetime.now(timezone.utc)
        return {"starts_at": _iso_in(start, zone), "ends_at": _iso_in(end, zone),
                "timezone": tz_name or "UTC",
                "conflicts": conflicts, "calendar_checked": not partial,
                "available": False if conflicts else (None if partial else True),
                "past": past,
                "instruction": (
                    "This window is already in the past; say so. "
                    if past else "") + (
                    "No booking was made. Incomplete calendar data cannot confirm availability."
                    if partial else "No booking was made. Name only the returned conflict times."
                )}

    # ── Times we can offer ───────────────────────────────────────────────────

    def open_slots(self, company_id: str, *, duration_minutes: int = 30,
                   count: int = 3, earliest: str | None = None,
                   latest: str | None = None,
                   allow_outside_hours: bool = False,
                   lead_time_minutes: int | None = None) -> dict:
        """Real free times, or the reason there are none.

        Returns {slots, timezone, calendar_checked} or {error, code}. The error codes are
        the point - a caller that cannot schedule needs to know WHICH wall it hit, because
        they need different sentences said to the founder:

            SCHEDULING_NOT_CONFIGURED  nobody has said when this company works. Ask.
            NO_SLOTS                   the working week produced nothing in the horizon.
            ALL_BUSY                   it produced times and every one of them is taken.

        `calendar_checked` is False when the diary could not be read. It travels with the
        slots rather than replacing them, because times from an unreadable diary are still
        the best available answer - they just must not be presented as certain.

        AN INTERVIEW AND A MEETING ARE NOT THE SAME BOOKING. An interview belongs inside the
        working week - a candidate asked to take a call at nine in the evening reads it as
        what the company will be like to work for, and that is the offer being made before
        anyone discusses one. A meeting is the founder's own time: an evening call with a
        client in another timezone, coffee at eight on a Saturday, a partner who can only do
        early - all ordinary, and refusing them means the founder does it by hand instead.

        So `allow_outside_hours` is off by default, and the working week is always tried
        FIRST regardless: the hours stay the preference, and going outside them is what
        happens when the founder asked for something that does not fit inside.
        """
        cap = too_long_block(duration_minutes)
        if cap:
            return cap
        duration_minutes = int(duration_minutes)
        wanted = max(1, int(count or 1))
        generate = MAX_CANDIDATES

        # THE WINDOW GOES DOWN, not just across the results. Generation takes the opening
        # slots of each working day, so filtering afterwards can only ever remove - and an
        # afternoon request removed everything, on a diary that was completely free after
        # lunch. Passing the times in makes the generator look where the caller is asking.
        after, before = _parse(earliest), _parse(latest)
        from zoneinfo import ZoneInfo
        prefs = self._prefs.get(company_id)
        if not prefs.get("timezone"):
            return {"error": "Record a working timezone first.", "code": "SCHEDULING_NOT_CONFIGURED"}
        try:
            zone = ZoneInfo(prefs["timezone"])
        except (ValueError, KeyError):
            return {"error": "The recorded timezone cannot be resolved.", "code": "SCHEDULING_NOT_CONFIGURED"}
        # Bare dates refer to the company's day, not midnight UTC.
        if earliest and len(str(earliest)) == 10:
            after = datetime.fromisoformat(earliest).replace(tzinfo=zone)
        if latest and len(str(latest)) == 10:
            before = datetime.fromisoformat(latest).replace(tzinfo=zone) + timedelta(days=1)
        local_after = after.astimezone(zone) if after else None
        local_before = before.astimezone(zone) if before else None
        if before and before < datetime.now(timezone.utc):
            return {"error": "That window is already in the past. Use calendar(kind=check) "
                             "with starts_at/ends_at for a historical interval; slots only look forward.",
                    "code": "PAST_WINDOW"}
        # "Tomorrow morning" often arrives as 04:30 or 08:00, which is before this
        # company opens. That is the first working hours, not the small hours.
        work_start = time.fromisoformat(str(prefs.get("work_start") or "10:00")[:5])
        if local_after and local_after.time() < work_start:
            span = timedelta(minutes=duration_minutes)
            # A bare-date `latest` ends at the next midnight, which is still that day. Read
            # as "a different day", it shrank a whole-day request ("kal", "Monday") to the
            # first slot after opening - measured live, Monday answered "nothing free" with
            # 16:00-18:00 open because 10:00 was taken.
            that_day = bool(local_before and
                            (local_before - timedelta(microseconds=1)).date() == local_after.date())
            if that_day:
                span = max(local_before - local_after, span)
            # A window that runs on into later days keeps its end. Only the start moves
            # to opening time: "Tuesday or Wednesday", given as two bare dates, was cut
            # down to Tuesday's first half hour and came back as one slot out of three -
            # measured, with both afternoons free.
            later_day = bool(local_before and
                             (local_before - timedelta(microseconds=1)).date() > local_after.date())
            local_after = local_after.replace(
                hour=work_start.hour, minute=work_start.minute, second=0, microsecond=0)
            if not later_day and (
                    not that_day
                    or local_before < local_after + timedelta(minutes=duration_minutes)):
                local_before = local_after + span
            after, before = local_after, local_before
        same_day = bool(local_after and local_before and
                        local_after.date() == (local_before - timedelta(microseconds=1)).date())
        work_days = prefs.get("work_days") or [0, 1, 2, 3, 4]
        # Only a week the owner recorded can put a day outside it. With none recorded the
        # default days are where offers start, and a Saturday somebody asked for is found
        # by the outside-hours pass below instead of being refused here.
        if (same_day and local_after.weekday() not in work_days
                and (prefs.get("hours_recorded", True) or not allow_outside_hours)):
            return {"error": "That date is outside your recorded working week.",
                    "code": "OUTSIDE_WEEK"}
        proposed = self._prefs.propose_slots(
            company_id, duration_minutes=duration_minutes, count=generate,
            lead_time_minutes=lead_time_minutes,
            day_from=local_after.time() if local_after and local_before and local_after.date() == local_before.date() else None,
            day_to=local_before.time() if local_after and local_before and local_after.date() == local_before.date() else None,
            # The date half of `earliest`, which until now only narrowed the results.
            not_before=after,
            # Every grid point of every day - `_spread` chooses across days afterwards, from
            # times already known to be free.
            per_day_override=PER_DAY_ALL)
        # NOT_CONFIGURED travels intact - nobody has said when this company works, and no
        # fallback can invent that. NO_SLOTS is different: it means nothing fits inside the
        # working week, which for a general meeting is the exact case the fallback below
        # exists for. Returning here skipped it, so "coffee at 8pm" came back as "no times"
        # from a diary that was empty all evening.
        if proposed.get("error") and not (
                allow_outside_hours and proposed.get("code") == "NO_SLOTS"):
            if proposed.get("code") == "NO_SLOTS" and after:
                proposed["searched_from"] = _iso_in(after, zone)
                if before:
                    proposed["searched_until"] = _iso_in(before, zone)
                proposed["instruction"] = (
                    "Nothing free in searched_from–searched_until (company timezone, working hours). "
                    "Do not quote a clock before work_start.")
            return proposed

        times = [t for t in (_parse(s) for s in proposed.get("slots") or []) if t]

        # A floor without a ceiling turns "tomorrow" into "tomorrow onwards", which is a
        # different request and a wrong one: asked whether somebody is free tomorrow, the
        # email would offer them Wednesday and Thursday too. Both ends are dropped rather
        # than moved - moving one would invent a time nobody's working week said.
        if after:
            times = [t for t in times if t >= after]
        if before:
            # Inclusive of the whole day when only a date was given: "tomorrow" means the
            # end of tomorrow, not midnight at the start of it.
            times = [t for t in times if t + timedelta(minutes=duration_minutes) <= before]
        free, partial = [], False
        if times:
            free, _taken, partial = self.filter_busy(company_id, times, duration_minutes)

        # OUTSIDE THE WORKING WEEK, and only now. The order is the policy: the working week
        # is what gets offered, and this is reached by having found nothing inside it - not
        # by preferring it. An interview never gets here, because its caller does not allow
        # it; a founder's own evening call with another timezone does, because otherwise
        # the answer is "no times available" about a diary that is completely free.
        if not free and allow_outside_hours and (after or before):
            wide = self._prefs.propose_slots(
                company_id, duration_minutes=duration_minutes, count=generate,
                day_from=_time_of(local_after), day_to=_time_of(local_before),
                per_day_override=PER_DAY_ALL,
                ignore_working_hours=True, not_before=after, lead_time_minutes=lead_time_minutes)
            outside = [t for t in (_parse(x) for x in wide.get("slots") or []) if t]
            if after:
                outside = [t for t in outside if t >= after]
            if before:
                outside = [t for t in outside if t + timedelta(minutes=duration_minutes) <= before]
            if outside:
                free, _taken, partial = self.filter_busy(
                    company_id, outside, duration_minutes)

        if not free:
            if after or before:
                return {"error": "nothing is free in that window inside the scheduling "
                                 "horizon", "code": "NO_SLOTS"}
            return {"error": "every workable time in the horizon is already booked",
                    "code": "ALL_BUSY"}

        return {"slots": [_iso_in(t, zone) for t in
                          self._spread(free, wanted, proposed.get("timezone"))],
                "timezone": proposed.get("timezone") or prefs.get("timezone"),
                "calendar_checked": not partial,
                "instruction": "Quote these starts_at values as written; the clock is already "
                               "in the company timezone. Do not treat a UTC clock as local."}

    def next_free_block(self, company_id: str, *, duration_minutes: int,
                        after: str | None = None) -> dict:
        """Earliest free block of `duration_minutes`, same working day first.

        `open_slots` spreads across days and only generates the opening of each morning,
        so a busy 10:30 jumped to next week's 10:00 while the same afternoon was free.
        This walks the rest of today densely, then each following working day.
        """
        cap = too_long_block(duration_minutes)
        if cap:
            return cap
        duration_minutes = int(duration_minutes)
        prefs = self._prefs.get(company_id)
        if not prefs.get("timezone"):
            return {"error": "Record a working timezone first.", "code": "SCHEDULING_NOT_CONFIGURED"}
        try:
            from zoneinfo import ZoneInfo
            zone = ZoneInfo(prefs["timezone"])
        except (ValueError, KeyError):
            return {"error": "The recorded timezone cannot be resolved.", "code": "SCHEDULING_NOT_CONFIGURED"}
        work_start = time.fromisoformat(str(prefs.get("work_start") or "10:00")[:5])
        work_end = time.fromisoformat(str(prefs.get("work_end") or "18:00")[:5])
        work_days = prefs.get("work_days") or [0, 1, 2, 3, 4]
        start = _parse(after) or datetime.now(timezone.utc)
        local = start.astimezone(zone)
        if local.time() < work_start:
            local = local.replace(hour=work_start.hour, minute=work_start.minute,
                                  second=0, microsecond=0)
            start = local

        def search(earliest_dt, latest_dt):
            return self.open_slots(
                company_id, duration_minutes=duration_minutes, count=1,
                earliest=earliest_dt.isoformat(), latest=latest_dt.isoformat(),
                lead_time_minutes=0)

        if local.weekday() in work_days:
            closes = local.replace(hour=work_end.hour, minute=work_end.minute,
                                   second=0, microsecond=0)
            if start < closes:
                found = search(start, closes)
                if found.get("slots"):
                    return found
        cursor = (local + timedelta(days=1)).replace(
            hour=work_start.hour, minute=work_start.minute, second=0, microsecond=0)
        for _ in range(14):
            if cursor.weekday() in work_days:
                closes = cursor.replace(hour=work_end.hour, minute=work_end.minute,
                                        second=0, microsecond=0)
                found = search(cursor, closes)
                if found.get("slots"):
                    return found
            cursor = (cursor + timedelta(days=1)).replace(
                hour=work_start.hour, minute=work_start.minute, second=0, microsecond=0)
        return {"error": "no free block of that length is open inside the working week",
                "code": "NO_SLOTS"}

    @staticmethod
    def _spread(free: list[datetime], wanted: int, tz_name: str | None) -> list[datetime]:
        """Pick `wanted` times across as many DAYS as possible, earliest first.

        Taking the first N free times looks equivalent and is not: they cluster into one
        morning, and four options inside one hour is one option with extra steps. Whoever
        cannot make that morning is out for a reason nobody intended.

        `propose_slots` already spreads what it generates - this exists because oversampling
        and then slicing undoes that. The day is the LOCAL one: a spread computed in UTC
        splits an Asia/Kolkata evening across two dates and calls that variety.
        """
        try:
            from zoneinfo import ZoneInfo

            tz = ZoneInfo(tz_name) if tz_name else timezone.utc
        except Exception:
            tz = timezone.utc

        by_day: dict = {}
        for t in sorted(free):
            by_day.setdefault(t.astimezone(tz).date(), []).append(t)

        # One pass per round: one time from each day in turn, so three options land on
        # three days before any day offers a second.
        #
        # AND A DIFFERENT HOUR EACH TIME. Taking the earliest from every day spreads the
        # DATES and leaves the CLOCK identical - measured, asking for six slots returned
        # six different days, every one of them at 10:00. That is the same failure this
        # method was written to avoid, arriving by the other road: somebody who cannot do
        # mornings is out of all six for one reason, and the founder looks unavailable for
        # most of a week they were free for.
        #
        # So each round reaches further into the day than the last: first the earliest
        # free time, then past the first third, then past the second. Every one of them is
        # still a real opening - this only chooses among times already known to be free.
        picked: list[datetime] = []
        taken = 0
        while len(picked) < wanted and any(by_day.values()):
            for day in sorted(by_day):
                if len(picked) >= wanted:
                    break
                times = by_day[day]
                if not times:
                    continue
                # Depth follows the COUNT SO FAR, not the round: three slots are all found
                # in the first pass over three different days, so a per-round rotation
                # never advances and every offer comes back at the same hour.
                # 1st → earliest, 2nd → a third into the day, 3rd → two thirds in.
                at = min(len(times) - 1, (len(times) * (taken % 3)) // 3)
                picked.append(times.pop(at))
                taken += 1
        return sorted(picked)

    # ── Whether a time is free ───────────────────────────────────────────────

    def filter_busy(self, company_id: str, times: list, duration_minutes: int):
        """Split `times` into (free, taken, partial).

        `partial` means the diary could not be fully seen. It is the truth rather than a
        constant: returned True on every path once, including the ones that had just read
        the calendar successfully, which made the caveat shown to founders into noise.
        """
        times = [t for t in (_parse(t) for t in times) if t]
        if not times:
            return [], [], False

        span = timedelta(minutes=max(15, int(duration_minutes or 30)))
        window_from = min(times) - timedelta(hours=2)
        window_to = max(times) + span + timedelta(hours=2)
        blocks, partial = self.busy_blocks(company_id, window_from, window_to, span)

        free, taken = [], []
        for t in sorted(times):
            # Real overlap, not proximity between start times. The version this replaced
            # treated every booking as `duration` long and centred on its start, so a
            # 15-minute standup blocked 45 minutes either side of itself and a three-hour
            # workshop blocked almost none of its own length.
            if any(t < ends and starts < t + span for starts, ends in blocks):
                taken.append(t)
            else:
                free.append(t)
        return free, taken, partial

    def busy_blocks(self, company_id: str, window_from: datetime, window_to: datetime,
                    default_span: timedelta):
        """(blocks, partial) - the taken windows in range, and whether we saw them all.

        TWO SOURCES, NOT EQUIVALENT. Google's freeBusy is asked first: it is the live
        diary, it covers events made outside this product, and it sees private events we
        are not allowed to read the contents of. Our own calendar rows are the fallback for
        a workspace with no calendar connected - a mirror, only ever as current as the last
        sync, and a workspace relying on it is told so through `partial`.
        """
        try:
            from app.services.scheduling.google_calendar_oauth_service import GoogleCalendarOAuthService
            from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService

            if GoogleCalendarOAuthService().connected(company_id):
                answer = GoogleCalendarSyncService().busy_windows_sync(
                    company_id, _iso(window_from), _iso(window_to))
                if not answer.get("error"):
                    return answer["busy"], False
                # Connected but unreadable - a dead grant, an outage. Fall through to the
                # mirror, which beats nothing, and keep `partial` so it gets said.
                log.warning(f"freeBusy unavailable for {company_id}: {answer.get('error')}")
        except Exception as e:
            log.warning(f"freeBusy check failed for {company_id}: {e}")

        try:
            from app.services.scheduling.calendar_service import CalendarService

            booked = CalendarService()._repo.busy_candidates(company_id, _iso(window_to))
        except Exception as e:
            # An unreadable diary must not silently become a fully booked one.
            log.warning(f"busy check unavailable for {company_id}: {e}")
            return [], True

        blocks = []
        for item in booked:
            if item.get("content_type") != "event" or item.get("status") in {"cancelled", "draft", "paused"}:
                continue
            # `scheduled_at` is the column. This read `scheduled_for` - the name the WRITE
            # side accepts as an alias - so every row parsed to None, the block list was
            # always empty, and the filter had never once removed a time.
            starts = _parse(item.get("scheduled_at"))
            if not starts:
                continue
            meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            ends = _parse(meta.get("ends_at"))
            if not ends or ends <= starts:
                minutes = meta.get("duration_minutes")
                try:
                    ends = starts + (timedelta(minutes=int(minutes)) if minutes
                                     else default_span)
                except (TypeError, ValueError):
                    ends = starts + default_span
            if starts < window_to and ends > window_from:
                blocks.append((starts, ends))
        return blocks, True
