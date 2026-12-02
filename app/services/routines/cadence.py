"""When a routine runs next: pure calendar arithmetic, no database and no clock of its own."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

CADENCES = ("daily", "weekly", "monthly")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class CadenceError(ValueError):
    """A schedule that cannot be run as given."""


@dataclass(frozen=True)
class Cadence:
    kind: str
    run_at: time
    timezone: str
    weekday: int | None = None      # 0 = Monday
    month_day: int | None = None    # 1-28, so every month has it

    @classmethod
    def build(cls, kind: str, run_at: str, tz: str, *, weekday=None, month_day=None) -> "Cadence":
        """A validated cadence from what a founder or a form gives."""
        kind = (kind or "").strip().lower()
        if kind not in CADENCES:
            raise CadenceError(f"Cadence must be one of {', '.join(CADENCES)}.")
        try:
            ZoneInfo((tz or "").strip())
        except (ZoneInfoNotFoundError, ValueError):
            raise CadenceError("Timezone must be an IANA name, e.g. Asia/Kolkata.") from None
        day = _weekday(weekday) if kind == "weekly" else None
        mday = _month_day(month_day) if kind == "monthly" else None
        return cls(kind, parse_time(run_at), tz.strip(), day, mday)

    def next_after(self, moment: datetime) -> datetime:
        """The first run strictly after `moment`, in UTC; missed occurrences are never backfilled."""
        zone = ZoneInfo(self.timezone)
        local = moment.astimezone(zone)
        for offset in range(0, 400):
            day = local.date() + timedelta(days=offset)
            if not self._runs_on(day):
                continue
            candidate = _at(day, self.run_at, zone)
            if candidate > moment:
                return candidate.astimezone(timezone.utc)
        raise CadenceError("No run found within a year.")    # unreachable for valid cadences

    def describe(self) -> str:
        """The schedule in one plain line, e.g. 'Every Monday at 09:00 (Asia/Kolkata)'."""
        at = self.run_at.strftime("%H:%M")
        if self.kind == "daily":
            when = "Every day"
        elif self.kind == "weekly":
            when = f"Every {WEEKDAYS[self.weekday].title()}"
        else:
            when = f"On day {self.month_day} of every month"
        return f"{when} at {at} ({self.timezone})"

    def local(self, moment: datetime) -> str:
        """A moment as the founder reads it, in the routine's own timezone."""
        return moment.astimezone(ZoneInfo(self.timezone)).strftime("%a %d %b %Y, %H:%M")

    def _runs_on(self, day: date) -> bool:
        if self.kind == "weekly":
            return day.weekday() == self.weekday
        if self.kind == "monthly":
            return day.day == self.month_day
        return True


def parse_time(value) -> time:
    """'9', '09:00', '9:30 pm' or a time -> a time; anything else is refused."""
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0, tzinfo=None)
    text = " ".join(str(value or "").strip().lower().split())
    for fmt in ("%H:%M", "%H", "%I:%M %p", "%I %p", "%I:%M%p", "%I%p", "%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    raise CadenceError("Time must look like 09:00 or 9:30 pm.")


def _weekday(value) -> int:
    if isinstance(value, int) and 0 <= value <= 6:
        return value
    name = str(value or "").strip().lower()
    for i, day in enumerate(WEEKDAYS):
        if name and day.startswith(name[:3]):
            return i
    raise CadenceError("A weekly routine needs a weekday, e.g. monday.")


def _month_day(value) -> int:
    try:
        day = int(value)
    except (TypeError, ValueError):
        day = 0
    if not 1 <= day <= 28:
        raise CadenceError("A monthly routine needs a day from 1 to 28.")
    return day


def _at(day: date, at: time, zone: ZoneInfo) -> datetime:
    """`at` on `day` in `zone`; a time skipped by a DST jump moves forward to exist."""
    local = datetime.combine(day, at, tzinfo=zone)
    round_trip = local.astimezone(timezone.utc).astimezone(zone)
    return local if round_trip.replace(tzinfo=None) == local.replace(tzinfo=None) else round_trip
