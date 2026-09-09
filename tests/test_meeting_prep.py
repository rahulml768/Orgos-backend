"""Meeting-aware Alex - the rules that decide whether he speaks at all.

Almost everything worth testing here is a reason to STAY QUIET. A brief that restates the
invite, a second copy of one already sent, a nudge about a meeting the founder has already
written up - each of those is how a founder learns to ignore the whole feature, so each gets
a test. The one thing that must never happen at all is the last test: claiming to know what
was said in a room we were not in.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.services.scheduling import meeting_prep_service as mps
from app.services.scheduling.meeting_prep_service import MeetingPrepService

OWNER = "founder@ourco.com"
COMPANY = {"id": "c1", "owner_id": "u1", "name": "OurCo"}


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def _row(**over):
    """A meeting an hour out, with a real outside guest, unless a test says otherwise."""
    row = {
        "id": "ev1",
        "company_id": "c1",
        "title": "Pricing call - Northwind",
        "content_type": "event",
        "status": "scheduled",
        "scheduled_at": _iso(datetime.now(timezone.utc) + timedelta(minutes=60)),
        "metadata": {"attendees": [OWNER, "dana@northwind.com"], "organizer": OWNER},
    }
    row.update(over)
    return row


class FakeItems:
    def __init__(self, rows=None):
        self.rows = list(rows or [])

    def list_range(self, company_id, start, end, *, status=None, content_type=None):
        out = []
        for r in self.rows:
            when = r.get("scheduled_at")
            if content_type and r.get("content_type") != content_type:
                continue
            if when and start <= when <= end:
                out.append(r)
        return out


class FakeMemory:
    def __init__(self, existing=None):
        self.rows = list(existing or [])          # (memory_type, content)
        self.saved = []

    def get_by_type(self, company_id, memory_type, limit=20):
        return [{"content": c} for t, c in self.rows if t == memory_type]

    def save(self, company_id, memory_type, title=None, content="", source="automatic"):
        self.rows.append((memory_type, content))
        self.saved.append((memory_type, content))
        return {"id": "m1"}

    def search(self, company_id, query, limit=5):
        return []


class FakeCompanies:
    def find_one(self, **kw):
        return COMPANY


def _service(rows=None, markers=None):
    svc = MeetingPrepService()
    svc._items = FakeItems(rows)
    svc._memory = FakeMemory(markers)
    svc._companies = FakeCompanies()
    # Both hit the database and neither is what these tests are about.
    svc._owner_email = lambda company: OWNER
    svc._context = lambda company_id, row, company: "\n\n=== THE MEETING ===\ncontext"
    return svc


@pytest.fixture
def sent(monkeypatch):
    """Capture everything that would have gone to Slack / inbox / the app."""
    out = []
    monkeypatch.setattr(
        "app.services.social.digest_delivery.deliver",
        lambda cid, company, body, **kw: out.append({"body": body, **kw}) or {},
    )
    return out


# ── What counts as a meeting at all ───────────────────────────────────────────

def test_focus_block_is_not_a_meeting(sent):
    """No outside attendee means it is time blocked out, not a meeting. The daily pass
    already sees anything with a date on it - briefing this would be a second ping about
    the same row."""
    svc = _service([_row(metadata={"attendees": [OWNER], "organizer": OWNER})])
    svc._review = lambda company, prompt: ("a brief", [{"tool": "get_tasks"}])

    assert svc.brief_upcoming("c1")["briefed"] == 0
    assert sent == []


def test_all_day_entry_is_not_a_meeting(sent):
    """Someone's leave, or a conference week - a marker, not a room to walk into."""
    svc = _service([_row(metadata={"attendees": [OWNER, "dana@northwind.com"],
                                   "all_day": True})])
    svc._review = lambda company, prompt: ("a brief", [{"tool": "get_tasks"}])

    assert svc.brief_upcoming("c1")["briefed"] == 0
    assert sent == []


def test_meeting_outside_the_window_waits(sent):
    """Tomorrow's meeting is briefed tomorrow. The whole value here is the timing."""
    far = _iso(datetime.now(timezone.utc) + timedelta(hours=20))
    svc = _service([_row(scheduled_at=far)])
    svc._review = lambda company, prompt: ("a brief", [{"tool": "get_tasks"}])

    assert svc.brief_upcoming("c1")["briefed"] == 0
    assert sent == []


def test_owner_is_not_an_external_attendee():
    meta = {"attendees": [OWNER, "DANA@northwind.com", OWNER.upper()]}
    assert MeetingPrepService._external_attendees(meta, OWNER) == ["dana@northwind.com"]


# ── When it does speak ────────────────────────────────────────────────────────

def test_real_meeting_is_briefed_everywhere(sent):
    svc = _service([_row()])
    svc._review = lambda company, prompt: ("*Who* - Dana runs ops at Northwind.",
                                           [{"tool": "search_memory"}])

    assert svc.brief_upcoming("c1")["briefed"] == 1
    assert len(sent) == 1
    assert sent[0]["kind"] == "meeting_prep"
    assert sent[0]["subject_id"] == "ev1"
    assert "Northwind" in sent[0]["body"]
    # The brief is kept, so Alex still has it when asked about Dana next month.
    assert any(t == "meeting_brief" for t, _ in svc._memory.saved)


# ── Reasons to stay quiet ─────────────────────────────────────────────────────

def test_nothing_worth_saying_sends_nothing(sent):
    """If we know nothing about them and nothing is open, the invite already said it all."""
    svc = _service([_row()])
    svc._review = lambda company, prompt: ("NOTHING_TO_REPORT", [{"tool": "search_memory"}])

    assert svc.brief_upcoming("c1")["briefed"] == 0
    assert sent == []


def test_a_run_that_looked_at_nothing_is_not_delivered(sent):
    """No tool calls means the text came from the prompt alone - it cannot be a finding."""
    svc = _service([_row()])
    svc._review = lambda company, prompt: ("Here's your prep!", [])

    assert svc.brief_upcoming("c1")["briefed"] == 0
    assert sent == []


def test_exhausted_run_is_not_delivered(sent):
    """Running out of rounds ends in an apology aimed at someone mid-conversation. Nobody
    is: this is unprompted mail."""
    svc = _service([_row()])
    svc._review = lambda company, prompt: (
        "That took more steps than expected - tell me to continue.", [{"tool": "get_tasks"}])

    assert svc.brief_upcoming("c1")["briefed"] == 0
    assert sent == []


def test_a_meeting_is_briefed_once(sent):
    svc = _service([_row()])
    svc._review = lambda company, prompt: ("prep", [{"tool": "search_memory"}])

    assert svc.brief_upcoming("c1")["briefed"] == 1
    assert svc.brief_upcoming("c1")["briefed"] == 0
    assert len(sent) == 1


def test_a_failed_brief_is_not_retried_every_tick(sent):
    """The marker is written before the run, so a meeting whose brief blew up is skipped
    rather than retried every thirty minutes until it starts."""
    svc = _service([_row()])

    def _boom(company, prompt):
        raise RuntimeError("model down")

    svc._review = _boom
    with pytest.raises(RuntimeError):
        svc.brief_upcoming("c1")
    assert ("meeting_prep_sent", "ev1") in svc._memory.saved

    svc._review = lambda company, prompt: ("prep", [{"tool": "get_tasks"}])
    assert svc.brief_upcoming("c1")["briefed"] == 0
    assert sent == []


# ── After the meeting ─────────────────────────────────────────────────────────

def _finished_row(minutes_ago=120, **over):
    return _row(scheduled_at=_iso(datetime.now(timezone.utc)
                                 - timedelta(minutes=minutes_ago)), **over)


def test_follow_up_after_a_briefed_meeting(sent):
    svc = _service([_finished_row()], markers=[("meeting_prep_sent", "ev1")])
    svc._compose_followup = lambda context: "How did Northwind go?"
    svc._already_captured = lambda company_id, since: False

    assert svc.follow_up_finished("c1")["sent"] == 1
    assert sent[0]["kind"] == "meeting_followup"
    assert sent[0]["subject_id"] == "ev1"


def test_no_follow_up_for_a_meeting_we_never_briefed(sent):
    """If it did not clear the bar for a brief, chasing its outcome is the busywork this
    is meant to replace."""
    svc = _service([_finished_row()], markers=[])
    svc._compose_followup = lambda context: "How did it go?"
    svc._already_captured = lambda company_id, since: False

    assert svc.follow_up_finished("c1")["sent"] == 0
    assert sent == []


def test_no_follow_up_while_they_are_still_in_the_room(sent):
    """Ten minutes in, on a meeting assumed to run 45."""
    svc = _service([_finished_row(minutes_ago=10)], markers=[("meeting_prep_sent", "ev1")])
    svc._compose_followup = lambda context: "How did it go?"
    svc._already_captured = lambda company_id, since: False

    assert svc.follow_up_finished("c1")["sent"] == 0
    assert sent == []


def test_stale_meeting_is_left_alone(sent):
    """Two days later the question is about something long forgotten."""
    svc = _service([_finished_row(minutes_ago=60 * 40)],
                   markers=[("meeting_prep_sent", "ev1")])
    svc._compose_followup = lambda context: "How did it go?"
    svc._already_captured = lambda company_id, since: False

    assert svc.follow_up_finished("c1")["sent"] == 0
    assert sent == []


def test_silence_when_the_founder_already_wrote_it_up(sent):
    """They logged tasks straight out of the meeting. Asking what came of it now reads as
    not having been paying attention - and it is still marked, so it stays quiet."""
    svc = _service([_finished_row()], markers=[("meeting_prep_sent", "ev1")])
    svc._compose_followup = lambda context: "How did it go?"
    svc._already_captured = lambda company_id, since: True

    assert svc.follow_up_finished("c1")["sent"] == 0
    assert sent == []
    assert ("meeting_followup_sent", "ev1") in svc._memory.saved


def test_follow_up_is_asked_never_asserted():
    """The one thing that must never happen: we were not in the room, so the prompt may
    ask what came out of the meeting and may never say it."""
    system = mps._FOLLOWUP_SYSTEM.lower()
    assert "you were not in the room" in system
    assert "no notes, no transcript" in system
    assert "may never say what came out of it" in system


def test_follow_up_has_no_tools_to_research_an_outcome():
    """It is composed by a plain LLM call rather than an agent run, so there is nothing
    for the model to go and 'find' about a meeting it did not attend."""
    import inspect
    src = inspect.getsource(MeetingPrepService._compose_followup)
    assert "_llm_call" in src
    assert "CeoAgent" not in src


# ── Timing helpers ────────────────────────────────────────────────────────────

def test_the_real_end_time_beats_any_assumption():
    """The calendar knows when the meeting ends. Nothing should be guessed over it - a
    three-hour workshop assumed to last 45 minutes gets nudged while it is still running."""
    svc = _service()
    start = datetime.now(timezone.utc)
    row = _row(scheduled_at=_iso(start), metadata={
        "attendees": ["dana@northwind.com"],
        "ends_at": _iso(start + timedelta(hours=3)),
        "duration_minutes": 45,          # must lose to the provider's own answer
    })
    assert svc._ended_at(row) == start + timedelta(hours=3)


def test_duration_is_used_when_there_is_no_end_time():
    """Our own rows carry a duration rather than an end - see the sync's `_create_event`."""
    svc = _service()
    start = datetime.now(timezone.utc)
    row = _row(scheduled_at=_iso(start),
               metadata={"attendees": ["dana@northwind.com"], "duration_minutes": 90})
    assert svc._ended_at(row) == start + timedelta(minutes=90)


def test_end_time_is_assumed_only_as_a_last_resort():
    """A row synced before ends_at existed, or one typed in by hand."""
    svc = _service()
    start = datetime.now(timezone.utc)
    row = _row(scheduled_at=_iso(start), metadata={"attendees": ["dana@northwind.com"]})
    assert svc._ended_at(row) == start + timedelta(minutes=mps.DEFAULT_MEETING_MINUTES)


def test_an_end_before_its_own_start_is_ignored():
    """Corrupt rather than informative - reporting a meeting that finished before it began
    would put the follow-up window permanently in the past."""
    svc = _service()
    start = datetime.now(timezone.utc)
    row = _row(scheduled_at=_iso(start), metadata={
        "attendees": ["dana@northwind.com"],
        "ends_at": _iso(start - timedelta(hours=1)),
    })
    assert svc._ended_at(row) == start + timedelta(minutes=mps.DEFAULT_MEETING_MINUTES)


def test_long_meeting_is_not_chased_while_it_is_still_running():
    """The bug this fixes, end to end: a three-hour workshop, ninety minutes in."""
    start = datetime.now(timezone.utc) - timedelta(minutes=90)
    row = _row(scheduled_at=_iso(start), metadata={
        "attendees": [OWNER, "dana@northwind.com"],
        "ends_at": _iso(start + timedelta(hours=3)),
    })
    svc = _service([row], markers=[("meeting_prep_sent", "ev1")])
    svc._compose_followup = lambda context: "How did it go?"
    svc._already_captured = lambda company_id, since: False

    assert svc.follow_up_finished("c1")["sent"] == 0


def test_lead_window_outruns_the_heartbeat():
    """If the window were not wider than the tick interval, a meeting could start inside
    the gap between two ticks and never be seen at all."""
    from app.main import HEARTBEAT_INTERVAL_SECONDS
    assert mps.LEAD_MINUTES * 60 > HEARTBEAT_INTERVAL_SECONDS * 2


# ── Sharing the briefings table with the morning briefing ─────────────────────

class _FakeQuery:
    """Enough of the postgrest builder to answer exists_today - including its habit of
    mutating in place and only failing on execute()."""

    def __init__(self, rows, kind_column: bool):
        self.rows, self.kind_column = rows, kind_column
        self.kind, self.n = None, None

    def table(self, _name):
        # A fresh builder per call, as the real client gives - so a query rebuilt from
        # .table() starts clean, while one that reuses an existing builder keeps the
        # filter that just failed on it.
        return _FakeQuery(self.rows, self.kind_column)

    def select(self, *_a):
        return self

    def gte(self, *_a):
        return self

    def lt(self, *_a):
        return self

    def eq(self, col, val):
        if col == "kind":
            # Real postgrest accepts the unknown column here and raises at execute().
            self.kind = val
        return self

    def limit(self, n):
        self.n = n
        return self

    def execute(self):
        from types import SimpleNamespace
        if self.kind is not None and not self.kind_column:
            raise RuntimeError('column daily_briefings.kind does not exist')
        rows = self.rows
        if self.kind is not None:
            rows = [r for r in rows if (r.get("kind") or "daily") == self.kind]
        return SimpleNamespace(data=rows[: self.n or 100])


def _briefings(rows, *, kind_column=True):
    from app.repositories.briefing_repository import BriefingRepository
    repo = BriefingRepository()
    repo._db = _FakeQuery(rows, kind_column)
    return repo


def test_a_meeting_brief_does_not_cancel_the_morning_briefing():
    """Both live in daily_briefings. A brief written at 08:30 used to look exactly like
    'already briefed today', costing the founder their 09:00 check-in entirely."""
    repo = _briefings([{"id": "b1", "kind": "meeting_prep"}])
    assert repo.exists_today("c1") is False

    repo = _briefings([{"id": "b1", "kind": "meeting_prep"}, {"id": "b2", "kind": "daily"}])
    assert repo.exists_today("c1") is True


def test_morning_briefing_dedupe_survives_a_db_without_the_kind_column():
    """Migration 058 may not have run. The filter then happens in Python - and must not
    re-run the query that just failed."""
    repo = _briefings([{"id": "b1"}], kind_column=False)
    assert repo.exists_today("c1") is True

    repo = _briefings([{"id": "b1", "kind": "meeting_prep"}], kind_column=False)
    assert repo.exists_today("c1") is False


def test_morning_briefing_dedupe_uses_the_company_local_day(monkeypatch):
    """A +14 company reaches morning while UTC is still on the previous date."""
    seen = []

    class WindowQuery(_FakeQuery):
        def table(self, _name):
            return self

        def gte(self, col, value):
            seen.append(("gte", col, value))
            return self

        def lt(self, col, value):
            seen.append(("lt", col, value))
            return self

    from app.repositories.briefing_repository import BriefingRepository

    repo = BriefingRepository()
    repo._db = WindowQuery([], True)
    local = datetime(2026, 9, 9, 9, 0, tzinfo=timezone(timedelta(hours=14)))
    monkeypatch.setattr("app.services.company.company_clock.local_now", lambda *a, **k: local)

    assert repo.exists_today("c1", company={"timezone": "Pacific/Kiritimati"}) is False
    assert ("gte", "sent_at", "2026-09-08T10:00:00+00:00") in seen
    assert ("lt", "sent_at", "2026-09-09T10:00:00+00:00") in seen
