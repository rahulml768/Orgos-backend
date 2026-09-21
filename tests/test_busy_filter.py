"""Which times are actually free - the check that decides what a stranger gets offered.

This filter existed and did nothing. It read `scheduled_for` from rows whose column is
`scheduled_at` - the name the WRITE side accepts as an alias - so every row parsed to None,
the block list was always empty, and every time handed to it came back free. A workspace
with a full diary was offering all of it.

The tests below are mostly about overlap arithmetic, because that is the part that has to
be right for the filter to be worth having: the old test asked whether two START times were
within one duration of each other, which is a different question and answers it wrongly in
both directions - a 15-minute standup blocked 45 minutes either side of itself, and a
three-hour workshop blocked almost none of its own length.
"""

from datetime import datetime, timedelta, timezone

from app.services.hiring.interview_invite_service import InterviewInviteService

def _future_tuesday() -> datetime:
    """A Tuesday two weeks out, 10:00 UTC. A fixed date went into the past and turned
    every window test into PAST_WINDOW - tested against the calendar, not the code."""
    day = datetime.now(timezone.utc).replace(hour=10, minute=0, second=0, microsecond=0)
    day += timedelta(days=14)
    return day + timedelta(days=(1 - day.weekday()) % 7)


BASE = _future_tuesday()


def _instants(slots):
    """Slots come back in the company's timezone; compare the moments, not the spelling."""
    return [datetime.fromisoformat(s) for s in slots]


def _patched(monkeypatch, rows=None, freebusy=None, connected=False):
    """A service whose only real code is the busy filter.

    `rows` are our own calendar mirror as the repository returns them - keyed
    `scheduled_at`, which is the point of half these tests. `freebusy` stands in for
    Google's answer. Both are patched on their modules because `_busy_blocks` imports
    them inside the call.
    """
    import app.services.scheduling.calendar_service as cal_mod
    import app.services.scheduling.google_calendar_oauth_service as oauth_mod
    import app.services.scheduling.google_calendar_sync_service as sync_mod

    class Calendar:
        @property
        def _repo(self):
            return self

        def busy_candidates(self, company_id, end):
            return list(rows or [])

        def list_range(self, company_id, start, end):
            return list(rows or [])

    class OAuth:
        def connected(self, company_id):
            return connected

    class Sync:
        def busy_windows_sync(self, company_id, start, end):
            return freebusy if freebusy is not None else {"error": "no", "code": "FAILED"}

    monkeypatch.setattr(cal_mod, "CalendarService", Calendar)
    monkeypatch.setattr(oauth_mod, "GoogleCalendarOAuthService", OAuth)
    monkeypatch.setattr(sync_mod, "GoogleCalendarSyncService", Sync)
    return InterviewInviteService.__new__(InterviewInviteService)


def _row(starts, minutes=60):
    return {"id": "x", "title": "Booked", "content_type": "event",
            "scheduled_at": starts.isoformat(),
            "metadata": {"ends_at": (starts + timedelta(minutes=minutes)).isoformat()}}


# ── The column ───────────────────────────────────────────────────────────────

def test_a_booked_meeting_is_actually_seen(monkeypatch):
    """The regression this file exists for: rows are keyed `scheduled_at`."""
    svc = _patched(monkeypatch, rows=[_row(BASE)])
    free, taken, _ = svc._filter_busy("co1", [BASE], 45)

    assert taken == [BASE]
    assert free == []


def test_a_row_with_no_time_is_not_a_block(monkeypatch):
    svc = _patched(monkeypatch, rows=[{"id": "x", "scheduled_at": None, "metadata": {}}])
    free, taken, _ = svc._filter_busy("co1", [BASE], 45)

    assert free == [BASE] and taken == []


# ── Overlap, not proximity ───────────────────────────────────────────────────

def test_a_slot_starting_when_the_meeting_ends_is_free(monkeypatch):
    """Back-to-back is not a clash. The old proximity test called it one."""
    svc = _patched(monkeypatch, rows=[_row(BASE, minutes=60)])
    free, taken, _ = svc._filter_busy("co1", [BASE + timedelta(minutes=60)], 45)

    assert taken == [] and len(free) == 1


def test_a_slot_starting_before_but_running_into_it_is_taken(monkeypatch):
    """The clash the start-time comparison missed: we arrive first and overrun."""
    svc = _patched(monkeypatch, rows=[_row(BASE, minutes=60)])
    free, taken, _ = svc._filter_busy("co1", [BASE - timedelta(minutes=15)], 45)

    assert free == [] and len(taken) == 1


def test_a_long_meeting_blocks_all_of_its_own_length(monkeypatch):
    """Three hours booked means three hours gone - not one slot-length of it."""
    svc = _patched(monkeypatch, rows=[_row(BASE, minutes=180)])
    times = [BASE + timedelta(hours=h) for h in (0, 1, 2, 3)]
    free, taken, _ = svc._filter_busy("co1", times, 45)

    assert len(taken) == 3                       # 10:00, 11:00, 12:00
    assert free == [BASE + timedelta(hours=3)]   # 13:00, when it ends


def test_a_short_meeting_does_not_block_the_hour_around_it(monkeypatch):
    """A 15-minute standup used to take out 45 minutes either side of itself."""
    svc = _patched(monkeypatch, rows=[_row(BASE, minutes=15)])
    free, taken, _ = svc._filter_busy("co1", [BASE + timedelta(minutes=15)], 45)

    assert taken == [] and len(free) == 1


def test_a_row_without_an_end_falls_back_to_the_slot_length(monkeypatch):
    row = _row(BASE)
    row["metadata"] = {}
    svc = _patched(monkeypatch, rows=[row])
    free, taken, _ = svc._filter_busy("co1", [BASE, BASE + timedelta(minutes=45)], 45)

    assert taken == [BASE]
    assert free == [BASE + timedelta(minutes=45)]


# ── Which diary was read, and saying so ──────────────────────────────────────

def test_google_is_asked_first_and_the_answer_is_not_partial(monkeypatch):
    """A live freeBusy answer is complete - so the caveat must not be shown."""
    svc = _patched(monkeypatch, connected=True, rows=[],
                   freebusy={"busy": [(BASE, BASE + timedelta(minutes=60))]})
    free, taken, partial = svc._filter_busy("co1", [BASE, BASE + timedelta(hours=2)], 45)

    assert taken == [BASE]
    assert partial is False


def test_google_answering_nothing_is_a_free_diary_not_a_failure(monkeypatch):
    svc = _patched(monkeypatch, connected=True, rows=[_row(BASE)], freebusy={"busy": []})
    free, taken, partial = svc._filter_busy("co1", [BASE], 45)

    # The mirror says busy and Google says free. Google wins - it is the live diary, and
    # the mirror is only ever as current as the last sync.
    assert free == [BASE] and partial is False


def test_a_dead_grant_falls_back_to_the_mirror_and_admits_it(monkeypatch):
    """Connected but unreadable. Better than nothing, and it has to be said."""
    svc = _patched(monkeypatch, connected=True, rows=[_row(BASE)],
                   freebusy={"error": "401", "code": "FREEBUSY_FAILED"})
    free, taken, partial = svc._filter_busy("co1", [BASE], 45)

    assert taken == [BASE]
    assert partial is True


def test_no_calendar_connected_reads_the_mirror_and_admits_it(monkeypatch):
    svc = _patched(monkeypatch, connected=False, rows=[_row(BASE)])
    free, taken, partial = svc._filter_busy("co1", [BASE], 45)

    assert taken == [BASE]
    assert partial is True


def test_a_calendar_that_cannot_be_read_at_all_blocks_nothing(monkeypatch):
    """An unreadable diary must not silently become a fully booked one."""
    import app.services.scheduling.calendar_service as cal_mod

    class Broken:
        def list_range(self, *a, **k):
            raise RuntimeError("down")

    svc = _patched(monkeypatch, connected=False)
    monkeypatch.setattr(cal_mod, "CalendarService", Broken)
    free, taken, partial = svc._filter_busy("co1", [BASE], 45)

    assert free == [BASE] and taken == [] and partial is True


# ── Availability outside hiring ──────────────────────────────────────────────
#
# The same working week, asked without a requisition in the room. What these guard is the
# rule the hiring flow was built on and that generalising must not quietly drop: a company
# that has not said when it works gets asked, never guessed at.

class _Prefs:
    """Stands in for the recorded working week."""

    def __init__(self, slots=None, error=None):
        self._slots, self._error = slots, error

    def get(self, company_id):
        return {"timezone": None if self._error else "Asia/Kolkata"}

    def propose_slots(self, company_id, *, duration_minutes=45, count=None, **kw):
        if self._error:
            return self._error
        return {"slots": [s.isoformat() for s in (self._slots or [])],
                "timezone": "Asia/Kolkata"}


def _avail(monkeypatch, slots=None, prefs_error=None, rows=None, freebusy=None,
           connected=False):
    from app.services.scheduling.availability_service import AvailabilityService

    _patched(monkeypatch, rows=rows, freebusy=freebusy, connected=connected)
    return AvailabilityService(prefs=_Prefs(slots=slots, error=prefs_error))


def test_a_company_that_never_said_when_it_works_is_asked_not_guessed(monkeypatch):
    """The rule that carries over from hiring, and the reason this is not arithmetic."""
    svc = _avail(monkeypatch, prefs_error={"error": "no working hours are recorded",
                                           "code": "SCHEDULING_NOT_CONFIGURED"})
    out = svc.open_slots("co1", duration_minutes=30, count=3)

    assert out["code"] == "SCHEDULING_NOT_CONFIGURED"
    assert "slots" not in out


def test_free_times_come_back_with_the_zone_they_are_in(monkeypatch):
    times = [BASE + timedelta(days=d) for d in range(4)]
    svc = _avail(monkeypatch, slots=times)
    out = svc.open_slots("co1", duration_minutes=30, count=3)

    assert len(out["slots"]) == 3
    assert out["timezone"] == "Asia/Kolkata"


def test_booked_times_are_dropped_before_anyone_is_offered_one(monkeypatch):
    times = [BASE + timedelta(days=d) for d in range(3)]
    svc = _avail(monkeypatch, slots=times, connected=True,
                 freebusy={"busy": [(BASE, BASE + timedelta(hours=1))]})
    out = svc.open_slots("co1", duration_minutes=30, count=3)

    assert BASE not in _instants(out["slots"])
    assert len(out["slots"]) == 2
    assert out["calendar_checked"] is True


def test_a_diary_we_could_not_read_is_reported_not_hidden(monkeypatch):
    """The slots are still the best answer available - they just are not certain."""
    svc = _avail(monkeypatch, slots=[BASE], connected=False)
    out = svc.open_slots("co1", duration_minutes=30, count=3)

    assert _instants(out["slots"]) == [BASE]
    assert out["calendar_checked"] is False


def test_everything_being_booked_is_its_own_answer(monkeypatch):
    svc = _avail(monkeypatch, slots=[BASE], connected=True,
                 freebusy={"busy": [(BASE, BASE + timedelta(hours=2))]})
    out = svc.open_slots("co1", duration_minutes=30, count=3)

    # Not "no slots" - the working week produced times and the diary took them. The
    # founder needs a different sentence for each.
    assert out["code"] == "ALL_BUSY"


def test_next_week_means_not_this_week(monkeypatch):
    """`earliest` is a floor. Times before it are dropped, never moved onto it."""
    times = [BASE + timedelta(days=d) for d in range(8)]
    svc = _avail(monkeypatch, slots=times)
    out = svc.open_slots("co1", duration_minutes=30, count=3,
                         earliest=(BASE + timedelta(days=5)).isoformat())

    assert _instants(out["slots"])[0] == BASE + timedelta(days=5)
    assert all(t >= BASE + timedelta(days=5) for t in _instants(out["slots"]))


def test_a_floor_past_the_horizon_says_so(monkeypatch):
    svc = _avail(monkeypatch, slots=[BASE])
    out = svc.open_slots("co1", duration_minutes=30, count=3,
                         earliest=(BASE + timedelta(days=90)).isoformat())

    assert out["code"] == "NO_SLOTS"


def test_tomorrow_means_tomorrow_not_tomorrow_onwards(monkeypatch):
    """A floor with no ceiling answers a different question than the one asked."""
    times = [BASE + timedelta(days=d) for d in range(4)]
    svc = _avail(monkeypatch, slots=times)
    out = svc.open_slots("co1", duration_minutes=30, count=3,
                         earliest=BASE.date().isoformat(),
                         latest=BASE.date().isoformat())

    assert _instants(out["slots"]) == [BASE]      # only the one day


def test_a_latest_date_covers_the_whole_of_that_day(monkeypatch):
    """'Tomorrow' is the end of tomorrow, not midnight at the start of it."""
    late = BASE.replace(hour=17)
    svc = _avail(monkeypatch, slots=[BASE, late, BASE + timedelta(days=1)])
    out = svc.open_slots("co1", duration_minutes=30, count=5,
                         latest=BASE.date().isoformat())

    assert late in _instants(out["slots"])
    assert BASE + timedelta(days=1) not in _instants(out["slots"])


def test_a_window_with_nothing_in_it_says_so(monkeypatch):
    svc = _avail(monkeypatch, slots=[BASE + timedelta(days=5)])
    out = svc.open_slots("co1", duration_minutes=30, count=3,
                         earliest=BASE.date().isoformat(),
                         latest=BASE.date().isoformat())

    assert out["code"] == "NO_SLOTS"
