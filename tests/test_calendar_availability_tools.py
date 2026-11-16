from datetime import datetime
from types import SimpleNamespace

import pytest

from app.agents.ceo.agent import CeoAgent
from app.services.scheduling.availability_service import AvailabilityService
from app.services.scheduling.meeting_prep_service import MeetingPrepService


@pytest.fixture(autouse=True)
def fixed_calendar_clock(monkeypatch):
    """These scenarios describe Sep 18/20 from the founder's Sep 17 perspective."""
    import datetime as clock_module
    import app.services.scheduling.availability_service as availability

    class ScenarioDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            current = cls(2026, 9, 17, 8, 30, tzinfo=clock_module.timezone.utc)
            return current.astimezone(tz) if tz else current.replace(tzinfo=None)

    # Availability imports datetime at module scope; Alex's scheduling tools
    # import it inside their handlers. Both must see the same scenario clock.
    monkeypatch.setattr(availability, "datetime", ScenarioDateTime)
    monkeypatch.setattr(clock_module, "datetime", ScenarioDateTime)


def stamp(hour):
    return f"2026-09-18T{hour:02d}:00:00+05:30"


@pytest.mark.parametrize("blocks,partial,expected", [
    ([], False, True), ([], True, None),
    ([(10, 12)], False, False), ([(10, 12)], True, False),
    ([(8, 10), (11, 12)], False, True),
])
def test_conflicts_and_uncertain_calendar(monkeypatch, blocks, partial, expected):
    service = AvailabilityService.__new__(AvailabilityService)
    def busy(company_id, *args):
        assert company_id == "company-a"
        return [(datetime.fromisoformat(stamp(a)), datetime.fromisoformat(stamp(b)))
                for a, b in blocks], partial
    monkeypatch.setattr(service, "busy_blocks", busy)
    result = service.check_window("company-a", starts_at=stamp(10), ends_at=stamp(11))
    assert result["available"] is expected
    assert result["calendar_checked"] is (not partial)


@pytest.mark.parametrize("start,end", [
    ("2026-09-18", stamp(11)), (stamp(11), stamp(10)),
    ("bad", stamp(11)), (stamp(10), "2026-10-18T11:00:00Z"),
])
def test_invalid_intervals_do_not_read_calendar(start, end):
    service = AvailabilityService.__new__(AvailabilityService)
    service.busy_blocks = lambda *a: pytest.fail("Invalid interval reached calendar")
    assert service.check_window("c", starts_at=start, ends_at=end)["code"] == "INVALID_WINDOW"


@pytest.mark.parametrize("kind,handler", [
    ("slots", "find_calendar_slots"), ("check", "check_calendar_window"),
])
def test_calendar_family_exposes_read_only_actions(kind, handler):
    agent = CeoAgent.__new__(CeoAgent)
    assert agent._expand_family_call("calendar", {"kind": kind}) == (handler, {})


def test_calendar_date_without_kind_is_slots_not_a_sync():
    agent = CeoAgent.__new__(CeoAgent)
    handler, args = agent._expand_family_call("calendar", {
        "date": "2026-09-20", "duration_minutes": 120, "action": "find"})
    assert handler == "find_calendar_slots"
    assert args["date"] == "2026-09-20"
    handler, args = agent._expand_family_call("calendar", {"action": "slots", "date": "2026-09-20"})
    assert handler == "find_calendar_slots"
    assert "action" not in args


def test_calendar_check_args_without_kind_stay_a_check():
    agent = CeoAgent.__new__(CeoAgent)
    handler, args = agent._expand_family_call("calendar", {
        "starts_at": stamp(10), "ends_at": stamp(11)})
    assert handler == "check_calendar_window"
    assert args["starts_at"] == stamp(10)


def test_slots_preserve_company_window_and_calendar_uncertainty(monkeypatch):
    monkeypatch.setattr(AvailabilityService, "__init__", lambda self: None)
    def slots(self, company_id, **kwargs):
        assert company_id == "company-a"
        assert kwargs == dict(duration_minutes=90, count=2,
                              earliest=stamp(10), latest=stamp(17), lead_time_minutes=0)
        return {"slots": [stamp(10)], "calendar_checked": False}
    monkeypatch.setattr(AvailabilityService, "open_slots", slots)
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "company-a"
    result, action = agent._calendar_availability("find_calendar_slots", {
        "duration_minutes": 90, "count": 2, "earliest": stamp(10), "latest": stamp(17)})
    assert result["calendar_checked"] is False
    assert "tentative" in result["instruction"]
    assert action["type"] == "calendar_availability"
    assert action["kind"] == "slots"


def test_slots_date_alias_scopes_one_company_day(monkeypatch):
    monkeypatch.setattr(AvailabilityService, "__init__", lambda self: None)
    def slots(self, company_id, **kwargs):
        assert company_id == "company-a"
        assert kwargs["earliest"] == kwargs["latest"] == "2026-09-20"
        assert kwargs["duration_minutes"] == 120
        return {"error": "no working slots fall inside the scheduling horizon",
                "code": "NO_SLOTS", "calendar_checked": True}
    monkeypatch.setattr(AvailabilityService, "open_slots", slots)
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "company-a"
    result, action = agent._calendar_availability("find_calendar_slots", {
        "duration_minutes": 120, "date": "2026-09-20"})
    assert result["code"] == "NO_SLOTS"
    assert action["type"] == "error"


def test_empty_tool_action_does_not_crash_metadata():
    from app.services.chat_service import _build_assistant_metadata
    meta = _build_assistant_metadata(
        [{}, None, {"type": "day_planned", "date": "2026-09-18"}],
        None, "c", "kal ka plan")
    assert meta["actions"][0]["type"] == "day_planned"


def test_meeting_prep_sets_background_language_contract(monkeypatch):
    monkeypatch.setattr(CeoAgent, "__init__", lambda self, cid: None)
    def run(self, company, history, user_message):
        assert "English" in self._response_reminder(user_message)["content"]
        assert "find_calendar_slots" in self._tools_override
        assert "schedule_event" not in self._tools_override
        return "Meeting preparation", []
    monkeypatch.setattr(CeoAgent, "run", run)
    service = MeetingPrepService.__new__(MeetingPrepService)
    assert service._review({"id": "c"}, "Quoted mail: kal kya karna hai")[0]


def test_meeting_followup_keeps_english_with_hindi_context(monkeypatch):
    from app.agents.ceo import agent
    def llm(*args, **kwargs):
        assert "English" in kwargs["messages"][0]["content"]
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="What was decided?"))])
    monkeypatch.setattr(agent, "_llm_call", llm)
    service = MeetingPrepService.__new__(MeetingPrepService)
    assert service._compose_followup("kal kya karna hai") == "What was decided?"


def test_slot_clock_is_converted_to_working_timezone(monkeypatch):
    class Prefs:
        def get(self, cid):
            return {"timezone": "Asia/Kolkata"}

        def propose_slots(self, cid, **kwargs):
            assert kwargs["day_from"].isoformat() == "14:00:00"
            assert kwargs["day_to"].isoformat() == "16:00:00"
            return {"slots": ["2026-09-18T08:30:00Z"], "timezone": "Asia/Kolkata"}
    svc = AvailabilityService(Prefs())
    monkeypatch.setattr(svc, "filter_busy", lambda cid, times, duration: (times, [], False))
    result = svc.open_slots("c", earliest="2026-09-18T08:30:00Z", latest="2026-09-18T10:30:00Z")
    assert result["calendar_checked"]


@pytest.mark.parametrize("available", [False, None])
def test_booking_cannot_skip_new_conflict_check_with_hours_confirmation(monkeypatch, available):
    from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService
    monkeypatch.setattr(AvailabilityService, "check_window", lambda *a, **k: {"available": available})
    async def never(*a, **k):
        pytest.fail("A booking with a conflict or unknown availability reached Google")
    monkeypatch.setattr(GoogleCalendarSyncService, "create_meeting", never)
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "c"
    agent._event_sanity = lambda *a, **k: ""
    result, _ = agent._schedule_event({"title": "Review", "starts_at": stamp(10), "confirmed": True})
    assert result["needs_confirmation"]
    result, _ = agent._schedule_event({"title": "Review", "starts_at": stamp(10), "availability_confirmed": True})
    assert "error" in result  # cannot fabricate consent in the same turn


def test_verified_free_booking_reaches_writer_with_requested_duration(monkeypatch):
    from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService
    monkeypatch.setattr(AvailabilityService, "check_window", lambda *a, **k: {"available": True})
    async def create(self, cid, **kwargs):
        assert cid == "c" and kwargs["duration_minutes"] == 90
        return {"id": "event", "htmlLink": "https://calendar.google.com/event"}
    monkeypatch.setattr(GoogleCalendarSyncService, "create_meeting", create)
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "c"
    agent._event_sanity = lambda *a, **k: ""
    result, _ = agent._schedule_event({"title": "Review", "starts_at": stamp(10), "duration_minutes": 90})
    assert result["success"]


def test_focus_booking_never_invites_attendees(monkeypatch):
    monkeypatch.setattr(AvailabilityService, "check_window", lambda *a, **k: {"available": True})
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "c"
    agent._schedule_event = lambda args: (args, {})
    result, _ = agent._reserve_focus_time({"title": "Write", "starts_at": stamp(10), "duration_minutes": 60,
                                         "attendees": ["other@example.com"], "confirmed": True})
    assert result["attendees"] == [] and result["confirmed"] is False


def test_busy_focus_moves_to_next_free_block(monkeypatch):
    checks = {"n": 0}
    def check(self, cid, **kwargs):
        checks["n"] += 1
        return {"available": checks["n"] > 1}
    monkeypatch.setattr(AvailabilityService, "check_window", check)
    monkeypatch.setattr(AvailabilityService, "next_free_block",
                        lambda *a, **k: {"slots": [stamp(14)]})
    monkeypatch.setattr(AvailabilityService, "__init__", lambda self: None)
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "c"
    agent._schedule_event = lambda args: ({"success": True, **args}, {"type": "event_scheduled"})
    result, _ = agent._reserve_focus_time({
        "title": "Write", "starts_at": stamp(10), "duration_minutes": 120})
    assert result["success"] and result["moved"] is True
    assert result["starts_at"] == stamp(14)


def test_slots_duration_over_eight_hours_is_too_long():
    from app.services.scheduling.availability_service import too_long_block
    cap = too_long_block(720)
    assert cap["code"] == "TOO_LONG" and cap["max_minutes"] == 480
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "company-a"
    result, action = agent._calendar_availability("find_calendar_slots", {"duration_minutes": 720})
    assert result["code"] == "TOO_LONG"
    assert action["type"] == "error"
    result, action = agent._reserve_focus_time({"title": "Write", "duration_minutes": 720})
    assert result["code"] == "TOO_LONG"


def test_spoken_twelve_hours_is_too_long_even_when_args_are_capped():
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "company-a"
    agent._current_user_message = "12 ghante ka focus block reserve karo"
    result, _ = agent._calendar_availability(
        "find_calendar_slots", {"duration_minutes": 480})
    assert result["code"] == "TOO_LONG"
    result, _ = agent._reserve_focus_time({"title": "Write", "duration_minutes": 480})
    assert result["code"] == "TOO_LONG"


def test_next_free_block_searches_same_day_afternoon_first():
    from types import SimpleNamespace
    from app.services.scheduling.availability_service import AvailabilityService
    service = AvailabilityService.__new__(AvailabilityService)
    calls = []
    def open_slots(self, cid, **kw):
        calls.append(kw)
        return {"slots": ["2026-09-18T14:00:00+05:30"], "timezone": "Asia/Kolkata",
                "calendar_checked": True}
    service.open_slots = open_slots.__get__(service, AvailabilityService)
    service._prefs = SimpleNamespace(get=lambda cid: {
        "timezone": "Asia/Kolkata", "work_days": [0, 1, 2, 3, 4],
        "work_start": "10:00", "work_end": "18:00", "configured": True})
    out = service.next_free_block(
        "c", duration_minutes=120, after="2026-09-18T10:30:00+05:30")
    assert out["slots"][0].startswith("2026-09-18T14:00")
    assert len(calls) == 1
    assert str(calls[0]["latest"]).startswith("2026-09-18T18:00")


def test_kal_subah_anchor_is_working_hours_not_0430():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.services.scheduling.availability_service import focus_anchor
    prefs = {"timezone": "Asia/Kolkata", "work_start": "10:00", "work_end": "18:00",
             "work_days": [0, 1, 2, 3, 4]}
    now = datetime(2026, 9, 17, 14, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    stamp = focus_anchor(
        "kal subah 2 ghante focus time reserve kar do writing ke liye", prefs, now=now)
    assert stamp.startswith("2026-09-18T10:00")
    assert focus_anchor("kal 10:30 se 2 ghante focus reserve karo", prefs, now=now) is None
    evening = focus_anchor(
        "kal shaam 2 ghante focus time reserve kar do writing ke liye", prefs, now=now)
    assert evening.startswith("2026-09-18T16:00")


def test_subah_slot_window_is_clamped_to_working_hours():
    from types import SimpleNamespace
    from datetime import datetime
    from zoneinfo import ZoneInfo
    captured = {}
    prefs = SimpleNamespace(
        get=lambda cid: {"timezone": "Asia/Kolkata", "work_start": "10:00",
                         "work_end": "18:00", "work_days": [0, 1, 2, 3, 4]},
        propose_slots=lambda *a, **k: captured.update(k) or {
            "error": "nothing", "code": "NO_SLOTS"},
    )
    service = AvailabilityService(prefs=prefs)
    service.open_slots(
        "c", duration_minutes=120,
        earliest="2026-09-18T08:00:00+05:30", latest="2026-09-18T10:00:00+05:30")
    assert captured["not_before"].astimezone(ZoneInfo("Asia/Kolkata")).hour == 10
    latest = captured.get("day_to")
    assert latest is None or latest.hour >= 12 or str(captured["not_before"]).startswith("2026-09-18T10:00")


def test_sunday_slots_are_outside_the_working_week():
    from types import SimpleNamespace
    prefs = SimpleNamespace(
        get=lambda cid: {"timezone": "Asia/Kolkata", "work_start": "10:00",
                         "work_end": "18:00", "work_days": [0, 1, 2, 3, 4]},
        propose_slots=lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("Sunday should not generate slots")),
    )
    out = AvailabilityService(prefs=prefs).open_slots(
        "c", duration_minutes=120, earliest="2026-09-20", latest="2026-09-20")
    assert out["code"] == "OUTSIDE_WEEK"


def test_sunday_named_in_message_pins_slot_window_without_date_arg(monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.services.scheduling.availability_service import spoken_calendar_day
    prefs = {"timezone": "Asia/Kolkata"}
    now = datetime(2026, 9, 17, 14, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    assert spoken_calendar_day(
        "is Sunday ko 2 ghante ka free slot dhundo", prefs, now=now) == "2026-09-20"
    assert spoken_calendar_day("parso ka plan", prefs, now=now) == "2026-09-19"
    captured = {}
    class Prefs:
        def get(self, cid):
            return {"timezone": "Asia/Kolkata", "work_days": [0, 1, 2, 3, 4],
                    "work_start": "10:00"}
    monkeypatch.setattr(AvailabilityService, "__init__",
                        lambda self, prefs=None: setattr(self, "_prefs", Prefs()))
    monkeypatch.setattr(AvailabilityService, "open_slots",
                        lambda self, cid, **kw: captured.update(kw) or {
                            "error": "That date is outside your recorded working week.",
                            "code": "OUTSIDE_WEEK"})
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "c"
    agent._current_user_message = "is Sunday ko 2 ghante ka free slot dhundo"
    result, _ = agent._calendar_availability(
        "find_calendar_slots", {"duration_minutes": 120})
    assert captured.get("earliest") == captured.get("latest") == "2026-09-20"
    assert result["code"] == "OUTSIDE_WEEK"


def test_autonomous_runs_cannot_create_reminders_watches_or_focus_blocks():
    from app.services.company.proactive_service import SAFE_TOOLS
    assert "plan_day" in SAFE_TOOLS
    assert not {"personal_reminder", "watch_condition", "reserve_focus_time"} & SAFE_TOOLS


@pytest.mark.parametrize("calendar", [None, {}, {"busy": [{"start": "bad", "end": "bad"}]}])
def test_missing_or_malformed_google_calendar_never_claims_free(monkeypatch, calendar):
    import asyncio
    from app.services.scheduling import google_calendar_sync_service as module
    class Client:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            pass
        async def post(self, *a, **k):
            return SimpleNamespace(status_code=200, json=lambda: {"calendars": {"primary": calendar}})
    async def token(cid):
        return "test-token"
    service = module.GoogleCalendarSyncService.__new__(module.GoogleCalendarSyncService)
    service._oauth = SimpleNamespace(access_token=token)
    service._integrations = SimpleNamespace(get_by_company_and_provider=lambda *a: {"config": {}})
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda **k: Client())
    result = asyncio.run(service.busy_windows("c", stamp(10), stamp(11)))
    assert result["code"] == "FREEBUSY_FAILED"
