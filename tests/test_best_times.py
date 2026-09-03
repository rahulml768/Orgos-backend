"""Buffer: name a peak only from published posts; otherwise unknown — never 10am."""
from datetime import datetime, timezone

from app.agents.marketing.best_times import (
    PLAN_HOUR, harvest_best_times, hour_for, looks_like_cadence_only,
    published_hours, stamp_slots,
)


def test_cadence_question_is_the_card_not_a_spreadsheet():
    assert looks_like_cadence_only("organic social ka posting cadence kya hona chahiye")
    assert looks_like_cadence_only("best time to post on LinkedIn?")
    assert not looks_like_cadence_only("hamara posting calendar agle hafte ka bana do")


def test_thin_history_is_unknown_and_plan_hour_is_not_10():
    pack = {
        "timezone": "UTC",
        "platforms": [{
            "platform": "linkedin", "basis": "unknown", "slots": [],
            "plan": [{"weekday": "Tue", "hour": PLAN_HOUR, "label": "unmeasured plan"}],
        }],
    }
    hour, basis = hour_for(pack, "LinkedIn")
    assert basis == "unknown"
    assert hour == 9
    assert hour != 10


def test_five_posts_at_varied_hours_are_measured():
    tz = timezone.utc
    items = []
    for i, hour in enumerate((8, 8, 9, 11, 14, 8)):
        items.append({
            "platform": "linkedin", "status": "published",
            "scheduled_at": datetime(2026, 6, 1 + i, hour, 0, tzinfo=tz).isoformat(),
        })
    hours = published_hours(items, tz=tz)
    assert len(hours["linkedin"]) >= 5
    from app.agents.marketing.best_times import _looks_like_defaulted
    assert not _looks_like_defaulted([h for _, h in hours["linkedin"]])


def test_a_column_of_10am_stamps_is_not_a_peak():
    from app.agents.marketing.best_times import _looks_like_defaulted
    assert _looks_like_defaulted([10] * 8)


def test_stamp_overwrites_an_invented_10am():
    pack = {
        "timezone": "UTC",
        "platforms": [{
            "platform": "linkedin", "basis": "unknown",
            "plan": [{"weekday": "Tue", "hour": 9}],
        }],
    }
    out = stamp_slots([
        {"week": 1, "date_slot": "Tue 10:00", "platform": "LinkedIn", "theme": "Launch"},
    ], pack)
    assert out
    assert "10:00" not in (out[0].get("date_slot") or "")
    assert "09:00" in (out[0].get("date_slot") or "")
    assert "unmeasured" in (out[0].get("date_slot") or "")
    dt = datetime.fromisoformat(out[0]["scheduled_at"])
    assert dt.hour == 9


def test_harvest_finds_best_times_on_the_calendar_action():
    pack = {"timezone": "UTC", "platforms": [{"platform": "linkedin", "basis": "unknown"}]}
    found = harvest_best_times({
        "actions": [{"type": "social_publishing_calendar", "best_times": pack}],
    })
    assert found and found["platforms"][0]["basis"] == "unknown"


def test_calendar_ingest_no_longer_defaults_to_10am():
    from app.services.scheduling.calendar_service import CalendarService
    base = datetime(2026, 6, 1, tzinfo=timezone.utc)
    out = CalendarService()._parse_scheduled(None, "2026-06-15", base)
    assert "2026-06-15" in out
    assert "T10:" not in out
    assert "T09:" in out
