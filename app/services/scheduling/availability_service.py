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

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: How many raw slots to generate per slot actually wanted. The busy filter removes some,
#: and an `earliest` cut-off removes more, so asking for exactly what we need returns fewer
#: than we need on any diary that is not empty.
# Twelve, not six. Generation walks each working day from its start, so the candidate
# pool IS the front of the day - at six, three slots came from eighteen candidates that
# barely reached lunchtime, and _spread could only ever choose between 10:00, 10:30 and
# 11:00. Spreading the hour needs a day to spread across. MAX_GENERATED still caps the
# work, and every extra candidate is discarded in the same pass.
OVERSAMPLE = 12

#: Ceiling on that oversampling. Generating a hundred candidate times to hand back three is
#: work nobody sees, and the horizon runs out long before it helps.
MAX_GENERATED = 40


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

    # ── Times we can offer ───────────────────────────────────────────────────

    def open_slots(self, company_id: str, *, duration_minutes: int = 30,
                   count: int = 3, earliest: str | None = None,
                   latest: str | None = None,
                   allow_outside_hours: bool = False) -> dict:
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
        wanted = max(1, int(count or 1))
        generate = min(MAX_GENERATED, wanted * OVERSAMPLE)

        # THE WINDOW GOES DOWN, not just across the results. Generation takes the opening
        # slots of each working day, so filtering afterwards can only ever remove - and an
        # afternoon request removed everything, on a diary that was completely free after
        # lunch. Passing the times in makes the generator look where the caller is asking.
        after, before = _parse(earliest), _parse(latest)
        same_day = bool(after and before and after.date() == before.date())
        proposed = self._prefs.propose_slots(
            company_id, duration_minutes=duration_minutes, count=generate,
            day_from=after.timetz().replace(tzinfo=None) if after and (after.hour or after.minute) else None,
            day_to=before.timetz().replace(tzinfo=None) if before and (before.hour or before.minute) else None,
            # The date half of `earliest`, which until now only narrowed the results.
            not_before=after,
            # One day means spreading across days has nothing to spread over; the variety
            # the founder wants is inside that day.
            per_day_override=generate if same_day else None)
        # NOT_CONFIGURED travels intact - nobody has said when this company works, and no
        # fallback can invent that. NO_SLOTS is different: it means nothing fits inside the
        # working week, which for a general meeting is the exact case the fallback below
        # exists for. Returning here skipped it, so "coffee at 8pm" came back as "no times"
        # from a diary that was empty all evening.
        if proposed.get("error") and not (
                allow_outside_hours and proposed.get("code") == "NO_SLOTS"):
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
            if before.hour == 0 and before.minute == 0:
                before += timedelta(days=1)
            times = [t for t in times if t < before]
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
                day_from=_time_of(after), day_to=_time_of(before),
                per_day_override=generate if same_day else None,
                ignore_working_hours=True)
            outside = [t for t in (_parse(x) for x in wide.get("slots") or []) if t]
            if after:
                outside = [t for t in outside if t >= after]
            if before:
                outside = [t for t in outside if t < before]
            if outside:
                free, _taken, partial = self.filter_busy(
                    company_id, outside, duration_minutes)

        if not free:
            if after or before:
                return {"error": "nothing is free in that window inside the scheduling "
                                 "horizon", "code": "NO_SLOTS"}
            return {"error": "every workable time in the horizon is already booked",
                    "code": "ALL_BUSY"}

        return {"slots": [_iso(t) for t in
                          self._spread(free, wanted, proposed.get("timezone"))],
                "timezone": proposed.get("timezone"),
                "calendar_checked": not partial}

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

            booked = CalendarService().list_range(company_id, _iso(window_from),
                                                  _iso(window_to)) or []
        except Exception as e:
            # An unreadable diary must not silently become a fully booked one.
            log.warning(f"busy check unavailable for {company_id}: {e}")
            return [], True

        blocks = []
        for item in booked:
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
            blocks.append((starts, ends))
        return blocks, True
