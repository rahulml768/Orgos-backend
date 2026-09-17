from datetime import datetime
from types import SimpleNamespace

from app.agents.ceo.agent import CeoAgent


def setup(monkeypatch, fail_at=None):
    from app.services.scheduling import availability_service
    calls, booked = [], []
    prefs = {"configured": True, "timezone": "Asia/Kolkata", "work_days": [0, 1, 2, 3, 4],
             "work_start": "10:00", "work_end": "18:00"}
    def slots(cid, **args):
        calls.append(args)
        if len(calls) == fail_at:
            return {"calendar_checked": False, "slots": []}
        return {"calendar_checked": True, "slots": [args["earliest"]]}
    monkeypatch.setattr(availability_service, "AvailabilityService", lambda: SimpleNamespace(
        _prefs=SimpleNamespace(get=lambda cid: prefs), open_slots=slots))
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "company"
    agent._current_user_message = "Agale 4 weeks har Monday 90 min focus chahiye"
    def book(args):
        booked.append(args)
        return {"success": True, "starts_at": args["starts_at"]}, {}
    agent._schedule_event = book
    return agent, calls, booked


def test_weekly_focus_computes_four_mondays_with_no_attendees(monkeypatch):
    agent, calls, booked = setup(monkeypatch)
    result, _ = agent._reserve_focus_time({"title": "Focus", "duration_minutes": 90,
        "repeat": "weekly", "weekday": "monday", "occurrences": 4})
    assert result["success"] and len(booked) == 4
    dates = [datetime.fromisoformat(b["starts_at"]).date() for b in booked]
    assert all(d.weekday() == 0 for d in dates)
    assert all((b-a).days == 7 for a,b in zip(dates, dates[1:]))
    assert all(b["attendees"] == [] and b["duration_minutes"] == 90 for b in booked)


def test_unknown_availability_on_later_week_books_nothing(monkeypatch):
    agent, _, booked = setup(monkeypatch, fail_at=3)
    result, _ = agent._reserve_focus_time({"title": "Focus", "duration_minutes": 90,
        "repeat": "weekly", "weekday": "monday", "occurrences": 4})
    assert result["error"] and booked == []


def test_weekly_request_cannot_silently_become_one_off(monkeypatch):
    agent, calls, booked = setup(monkeypatch)
    result, _ = agent._reserve_focus_time({"title": "Focus", "duration_minutes": 90})
    assert "weekly" in result["error"] and not calls and not booked
