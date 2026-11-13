"""A company set up on a Thursday evening gets no 'morning' briefing that night, and its first week
is counted from the day it was made, not from a Monday before it existed."""
from datetime import date, datetime, timezone

from app.services.company import briefing_service as bs
from app.services.company import company_clock as clock
from app.services.departments.weekly import week_start


def test_week_start_is_monday_for_an_old_company_and_the_signup_day_for_a_new_one():
    thursday = date(2026, 11, 12)
    old = {"created_at": "2026-09-01T10:00:00+00:00", "timezone": "Asia/Kolkata"}
    new = {"created_at": "2026-11-12T09:00:00+00:00", "timezone": "Asia/Kolkata"}
    assert week_start(old, thursday) == date(2026, 11, 9)
    assert week_start(new, thursday) == date(2026, 11, 12)
    assert week_start({}, thursday) == date(2026, 11, 9)           # unknown age: the usual Monday


def test_created_on_local_day_uses_the_companys_own_clock(monkeypatch):
    monkeypatch.setattr(clock, "local_now",
                        lambda cid, company=None: datetime(2026, 11, 13, 1, 0, tzinfo=timezone.utc).astimezone(
                            __import__("zoneinfo").ZoneInfo("Asia/Kolkata")))
    # 2026-11-12 20:00 UTC is already 13 Nov 01:30 in Kolkata: made "today" there.
    assert clock.created_on_local_day("c", company={"created_at": "2026-11-12T20:00:00+00:00"})
    assert not clock.created_on_local_day("c", company={"created_at": "2026-11-10T20:00:00+00:00"})
    assert not clock.created_on_local_day("c", company={})


def test_the_scheduler_skips_a_company_made_today_and_briefs_an_older_one(monkeypatch):
    svc = bs.BriefingService.__new__(bs.BriefingService)
    new = {"id": "new", "owner_id": "u1", "created_at": "2026-11-13T00:00:00+00:00"}
    old = {"id": "old", "owner_id": "u2", "created_at": "2026-10-01T00:00:00+00:00"}
    svc._companies = type("C", (), {"get_all": lambda self: [new, old]})()
    svc._briefings = type("B", (), {"exists_today": lambda self, cid, company=None: False})()
    made = []
    svc.generate = lambda cid, owner: made.append(cid) or {"id": 1}
    monkeypatch.setattr(clock, "is_past_local_hour", lambda *a, **k: True)
    monkeypatch.setattr(clock, "created_on_local_day", lambda cid, company=None: cid == "new")
    assert svc.generate_for_all_companies(briefing_hour=8) == 1 and made == ["old"]
