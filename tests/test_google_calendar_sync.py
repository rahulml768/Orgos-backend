"""One diary, two places - and the three ways that always goes wrong.

Every naive calendar sync duplicates, echoes, or overwrites the wrong side. These hold
each of those shut, plus the one thing about disconnect that must never be got wrong:
meetings other people have accepted are not ours to delete out of their diaries.
"""

import asyncio

import pytest

from app.services.scheduling.calendar_service import CalendarService
from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService


class FakeItems:
    """Enough of CalendarRepository to watch what sync writes."""

    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.created, self.updated, self.deleted = [], [], []
        self._next = 1

    def get_by_external(self, company_id, source, external_id):
        for r in self.rows:
            if (r.get("company_id") == company_id and r.get("external_source") == source
                    and r.get("external_id") == external_id):
                return r
        return None

    def create_item(self, record):
        row = {"id": f"row{self._next}", **record}
        self._next += 1
        self.rows.append(row)
        self.created.append(row)
        return row

    def update_item(self, item_id, company_id, data):
        for r in self.rows:
            if r["id"] == item_id:
                r.update(data)
                self.updated.append((item_id, data))
                return r
        return None

    def delete_item(self, item_id, company_id):
        self.rows = [r for r in self.rows if r["id"] != item_id]
        self.deleted.append(item_id)
        return True

    def list_pushable(self, company_id, start, end, content_types=("event",)):
        return [r for r in self.rows
                if r.get("company_id") == company_id
                and not r.get("external_source")
                and r.get("content_type") in content_types
                and r.get("status") != "cancelled"]

    def delete_by_source(self, company_id, source):
        before = len(self.rows)
        self.rows = [r for r in self.rows if r.get("external_source") != source]
        return before - len(self.rows)

    def clear_external_link(self, company_id, source):
        n = 0
        for r in self.rows:
            if not r.get("external_source") and r.get("external_id"):
                r["external_id"] = None
                n += 1
        return n


def _svc(rows=None) -> tuple[GoogleCalendarSyncService, FakeItems]:
    svc = GoogleCalendarSyncService.__new__(GoogleCalendarSyncService)
    items = FakeItems(rows)
    svc._items = items
    return svc, items


def _event(**over):
    return {"id": "g1", "summary": "Standup", "status": "confirmed",
            "updated": "2026-08-05T09:00:00Z",
            "start": {"dateTime": "2026-08-06T09:00:00Z"},
            "htmlLink": "https://calendar.google.com/event?eid=g1", **over}


# ── Pulling Google's diary in ────────────────────────────────────────────────

def test_the_same_event_twice_is_one_row():
    """A retry, a second tab, two cron ticks overlapping - a diary that shows every
    meeting twice is one nobody trusts a third time."""
    svc, items = _svc()
    assert svc._absorb("co1", "primary", _event()) == "created"
    assert svc._absorb("co1", "primary", _event()) == "skipped"
    assert len(items.rows) == 1


def test_an_edit_in_google_updates_the_row_it_belongs_to():
    svc, items = _svc()
    svc._absorb("co1", "primary", _event())
    outcome = svc._absorb("co1", "primary",
                          _event(summary="Standup (moved)", updated="2026-08-05T11:00:00Z"))
    assert outcome == "updated"
    assert len(items.rows) == 1 and items.rows[0]["title"] == "Standup (moved)"


def test_an_event_cancelled_in_google_disappears_here():
    """A meeting shown as real after it was called off is worse than showing nothing."""
    svc, items = _svc()
    svc._absorb("co1", "primary", _event())
    assert svc._absorb("co1", "primary", _event(status="cancelled")) == "updated"
    assert items.rows == []


def test_a_cancellation_for_something_we_never_had_is_not_an_error():
    svc, items = _svc()
    assert svc._absorb("co1", "primary", _event(status="cancelled")) == "skipped"
    assert items.rows == []


def test_an_imported_event_keeps_the_time_it_ends():
    """Google says when the meeting finishes and we used to drop it, keeping only the
    start. Everything downstream then had to invent a length, which made a 15-minute
    standup and a 3-hour workshop identical - and the meeting follow-up would arrive
    while the founder was still in the room."""
    svc, items = _svc()
    svc._absorb("co1", "primary",
                _event(end={"dateTime": "2026-08-06T12:00:00Z"}))
    assert items.rows[0]["metadata"]["ends_at"] == "2026-08-06T12:00:00Z"


def test_an_all_day_event_keeps_its_end_date():
    """All-day entries carry `date`, not `dateTime`, in both start and end."""
    svc, items = _svc()
    svc._absorb("co1", "primary",
                _event(start={"date": "2026-08-06"}, end={"date": "2026-08-07"}))
    row = items.rows[0]
    assert row["metadata"]["all_day"] is True
    assert row["metadata"]["ends_at"] == "2026-08-07"


def test_an_event_with_no_end_is_still_absorbed():
    """A malformed or truncated event must not cost us the row - the reader falls back
    to an assumed length."""
    svc, items = _svc()
    assert svc._absorb("co1", "primary", _event()) == "created"
    assert items.rows[0]["metadata"]["ends_at"] is None


def test_an_imported_event_keeps_its_link_and_meet_address():
    svc, items = _svc()
    svc._absorb("co1", "primary", _event(hangoutLink="https://meet.google.com/abc-defg-hij"))
    row = items.rows[0]
    assert row["external_source"] == "google"
    assert row["external_hangout_link"] == "https://meet.google.com/abc-defg-hij"
    assert row["content_type"] == "event"


# ── Pushing ours out ─────────────────────────────────────────────────────────

def test_an_event_that_came_from_google_is_never_pushed_back():
    """The echo: pull, push, pull - one meeting becomes two, then four."""
    _, items = _svc([
        {"id": "row1", "company_id": "co1", "content_type": "event", "status": "scheduled",
         "external_source": "google", "external_id": "g1"},
        {"id": "row2", "company_id": "co1", "content_type": "event", "status": "scheduled"},
    ])
    pushable = items.list_pushable("co1", "s", "e")
    assert [r["id"] for r in pushable] == ["row2"]


def test_content_slots_stay_out_of_the_working_diary_by_default():
    """A diary full of 'Instagram post, 3pm' is a sync somebody turns off in a week."""
    _, items = _svc([
        {"id": "row1", "company_id": "co1", "content_type": "post", "status": "scheduled"},
        {"id": "row2", "company_id": "co1", "content_type": "event", "status": "scheduled"},
    ])
    assert [r["id"] for r in items.list_pushable("co1", "s", "e", ("event",))] == ["row2"]
    both = items.list_pushable("co1", "s", "e", ("event", "post"))
    assert len(both) == 2


# ── Disconnect ───────────────────────────────────────────────────────────────

def test_disconnect_removes_the_mirrors_and_leaves_real_meetings_alone():
    """The one that must never be got wrong: an interview other people have accepted is
    not ours to delete out of their calendars because an admin pressed Disconnect."""
    svc, items = _svc([
        {"id": "row1", "company_id": "co1", "external_source": "google", "external_id": "g1"},
        {"id": "row2", "company_id": "co1", "external_source": None, "external_id": "g2",
         "content_type": "event", "title": "Interview"},
    ])
    svc._oauth = type("O", (), {"revoke": staticmethod(
        lambda company_id: asyncio.sleep(0, result={"revoked_at_google": True}))})()

    result = asyncio.run(svc.disconnect("co1"))

    assert result["imported_events_removed"] == 1
    assert result["pushed_events_left_in_google"] == 1
    remaining = [r["id"] for r in items.rows]
    assert remaining == ["row2"]                 # our meeting survived here
    assert items.rows[0]["external_id"] is None  # and we no longer claim to control it


def test_sync_without_a_connection_says_so_rather_than_failing_quietly():
    svc, _ = _svc()
    svc._oauth = type("O", (), {
        "access_token": staticmethod(lambda company_id: asyncio.sleep(0, result=None)),
        "status": staticmethod(lambda company_id: {"connected": False}),
    })()
    out = asyncio.run(svc.sync("co1"))
    assert out["code"] == "NOT_CONNECTED"


# ── The calendar row itself ──────────────────────────────────────────────────

@pytest.mark.parametrize("field,value", [
    ("scheduled_for", "2026-08-10T10:00:00Z"),
    ("scheduled_at", "2026-08-10T10:00:00Z"),
])
def test_a_booked_interview_keeps_its_time_whichever_field_it_arrived_in(field, value):
    """The hiring pipeline has always said `scheduled_for`. Reading only `scheduled_at`
    meant every interview it booked was written with no time at all."""
    record = CalendarService()._normalize_record("co1", {
        "title": "Interview", "content_type": "event", field: value})
    assert record["scheduled_at"] == value


def test_a_meeting_is_not_filed_as_content():
    record = CalendarService()._normalize_record(
        "co1", {"title": "Interview", "content_type": "event"})
    assert record["content_type"] == "event"


def test_provider_identity_survives_normalisation():
    record = CalendarService()._normalize_record("co1", {
        "title": "Interview", "content_type": "event",
        "external_id": "g9", "external_hangout_link": "https://meet.google.com/x"})
    assert record["external_id"] == "g9"
    assert record["external_hangout_link"] == "https://meet.google.com/x"


# ── A grant the provider stopped honouring ───────────────────────────────────
# Google expires refresh tokens after 7 days while an app is in Testing. Holding a token
# is not the same as being connected, and a green dot over a dead link is how somebody
# spends a week believing the sync is broken software.

class FakeIntegrations:
    def __init__(self, config=None):
        self.row = {"company_id": "co1", "provider": "google_calendar",
                    "config": dict(config or {})}
        self.writes = 0

    def get_by_company_and_provider(self, company_id, provider):
        return dict(self.row)

    def merge_config(self, company_id, provider, patch):
        self.writes += 1
        self.row["config"].update(patch)
        return dict(self.row)

    def get_by_company(self, company_id):
        return [dict(self.row)]


def _oauth(config=None):
    from app.services.scheduling.google_calendar_oauth_service import GoogleCalendarOAuthService

    svc = GoogleCalendarOAuthService.__new__(GoogleCalendarOAuthService)
    svc._integrations = FakeIntegrations(config)
    svc._access = {}
    return svc, svc._integrations


def test_a_held_token_is_not_reported_as_a_working_connection():
    svc, _ = _oauth({"google_refresh_token": "r", "needs_reconnect": True,
                     "reconnect_reason": "invalid_grant"})
    status = svc.status("co1")
    assert status["connected"] is True          # we do hold one
    assert status["needs_reconnect"] is True    # and it is worth nothing
    assert status["reconnect_reason"] == "invalid_grant"


def test_a_dead_grant_is_recorded_once_not_on_every_retry():
    """A scheduled sync would otherwise rewrite the row every few minutes, and the
    timestamp would drift away from when it actually broke."""
    svc, integrations = _oauth({"google_refresh_token": "r"})
    svc._mark_grant_dead("co1", "invalid_grant")
    first_write = integrations.writes
    svc._mark_grant_dead("co1", "invalid_grant")
    assert integrations.writes == first_write
    assert integrations.row["config"]["grant_failed_at"]


def test_reconnecting_clears_the_flag():
    svc, integrations = _oauth({"google_refresh_token": "r", "needs_reconnect": True,
                                "reconnect_reason": "invalid_grant"})
    svc._mark_grant_live("co1")
    assert integrations.row["config"]["needs_reconnect"] is False
    assert svc.status("co1")["needs_reconnect"] is False


def test_never_connected_and_stopped_working_are_different_errors():
    """Only one of them is fixed by pressing Reconnect, so only one should say that."""
    svc, _ = _svc()
    svc._oauth = type("O", (), {
        "access_token": staticmethod(lambda company_id: asyncio.sleep(0, result=None)),
        "status": staticmethod(lambda company_id: {"connected": True,
                                                   "needs_reconnect": True,
                                                   "reconnect_reason": "invalid_grant"}),
    })()
    assert asyncio.run(svc.sync("co1"))["code"] == "NEEDS_RECONNECT"

    svc2, _ = _svc()
    svc2._oauth = type("O", (), {
        "access_token": staticmethod(lambda company_id: asyncio.sleep(0, result=None)),
        "status": staticmethod(lambda company_id: {"connected": False,
                                                   "needs_reconnect": False}),
    })()
    assert asyncio.run(svc2.sync("co1"))["code"] == "NOT_CONNECTED"


def test_alex_is_told_about_it_without_being_asked():
    """Nobody thinks to ask 'is my calendar still connected?' - they find out weeks later
    when a meeting they expected was never there. So it rides in the snapshot."""
    from app.agents.ceo.agent import build_system_prompt

    prompt = build_system_prompt(
        company={"name": "Acme", "industry": "SaaS"},
        connected_integrations=["google_calendar"],
        broken_grants=[{"provider": "google_calendar", "reason": "invalid_grant",
                        "since": "2026-08-01T00:00:00Z"}],
        departments=[], all_employees=[],
    )
    assert "STOPPED WORKING" in prompt
    assert "Google Calendar" in prompt
    assert "never say you have reconnected it" in prompt.lower()


def test_a_healthy_workspace_gets_no_such_warning():
    from app.agents.ceo.agent import build_system_prompt

    prompt = build_system_prompt(
        company={"name": "Acme", "industry": "SaaS"},
        connected_integrations=["google_calendar"], broken_grants=[],
        departments=[], all_employees=[])
    assert "STOPPED WORKING" not in prompt


# ── The slot the candidate picked becomes a real meeting ─────────────────────

def test_choosing_a_slot_creates_the_google_event_and_returns_the_link(monkeypatch):
    """This is the moment a video interview gets an address. Offering five times and
    booking the one they picked, then leaving them with nothing to join, would be a
    strange place to stop."""
    from app.services.hiring.interview_invite_service import InterviewInviteService

    svc = InterviewInviteService.__new__(InterviewInviteService)
    svc._cands = type("C", (), {"get_by_id": staticmethod(
        lambda cid: {"id": "c1", "name": "A Person",
                     "profile": {"email": "person@example.com"}})})()
    created = {}

    monkeypatch.setattr(
        "app.services.scheduling.google_calendar_oauth_service.GoogleCalendarOAuthService.connected",
        lambda self, company_id: True)

    async def fake_meeting(self, company_id, **kw):
        created.update(kw)
        return {"id": "gev1", "htmlLink": "https://calendar.google.com/e/gev1",
                "hangoutLink": "https://meet.google.com/abc-defg-hij"}

    monkeypatch.setattr(
        "app.services.scheduling.google_calendar_sync_service.GoogleCalendarSyncService.create_meeting",
        fake_meeting)

    items = []
    monkeypatch.setattr("app.services.scheduling.calendar_service.CalendarService.create_item",
                        lambda self, company_id, data: items.append(data) or {"id": "cal1"})

    from datetime import datetime, timezone
    invite = {"id": "i1", "company_id": "co1", "candidate_id": "c1",
              "requisition_id": "req1", "duration_minutes": 45, "note": "Tech round"}
    item_id, google = svc._book(invite, datetime(2026, 8, 10, 10, tzinfo=timezone.utc))

    assert google["hangoutLink"] == "https://meet.google.com/abc-defg-hij"
    # The candidate is on the invitation - Google is what actually tells them.
    assert created["attendees"] == ["person@example.com"]
    assert created["video"] is True
    # And the row knows it already exists over there, so the next sync does not duplicate it.
    assert items[0]["external_id"] == "gev1"
    assert items[0]["metadata"]["join_url"] == "https://meet.google.com/abc-defg-hij"
    assert item_id == "cal1"


def test_a_workspace_without_google_still_books_the_slot(monkeypatch):
    """The choice is the candidate's. It must survive us having no calendar connected."""
    from app.services.hiring.interview_invite_service import InterviewInviteService

    svc = InterviewInviteService.__new__(InterviewInviteService)
    svc._cands = type("C", (), {"get_by_id": staticmethod(lambda cid: {"id": "c1"})})()
    monkeypatch.setattr(
        "app.services.scheduling.google_calendar_oauth_service.GoogleCalendarOAuthService.connected",
        lambda self, company_id: False)
    monkeypatch.setattr("app.services.scheduling.calendar_service.CalendarService.create_item",
                        lambda self, company_id, data: {"id": "cal1"})

    from datetime import datetime, timezone
    item_id, google = svc._book(
        {"id": "i1", "company_id": "co1", "candidate_id": "c1", "duration_minutes": 30},
        datetime(2026, 8, 10, 10, tzinfo=timezone.utc))

    assert item_id == "cal1"
    assert google == {}
