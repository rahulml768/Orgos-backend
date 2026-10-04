"""Times are recorded, never guessed - and the deadline a company wrote down is read.

Both halves here exist because of the same failure: a field that looks like a commitment
and is not. `sla_days` sat in a form nobody was held to; scheduling hours did not exist at
all, so anything automatic would have had to invent a time zone on a candidate's behalf.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.services.hiring.process import HiringProcessService, normalize_steps
from app.services.hiring.scheduling import HiringSchedulingService


class FakeRepo:
    def __init__(self, row=None):
        self.row = dict(row) if row else None

    def get_for_company(self, company_id):
        return dict(self.row) if self.row else None

    def upsert_for_company(self, company_id, data):
        self.row = {**(self.row or {}), **data}
        return dict(self.row)


def _svc(row=None):
    return HiringSchedulingService(FakeRepo(row))


# ── Nothing is proposed until somebody says when they work ───────────────────

def test_no_hours_recorded_means_no_times_proposed():
    """The alternative is picking a time zone for a company that never named one, and a
    candidate in Manila being offered 3am."""
    out = _svc().propose_slots("co1")
    assert out["code"] == "SCHEDULING_NOT_CONFIGURED"
    assert "guessing" in out["error"]


def test_a_time_zone_we_cannot_resolve_is_refused_at_save():
    """A zone that does not resolve is worse than none: the times would look deliberate
    and be wrong by hours."""
    out = _svc().save("co1", {"timezone": "IST"})
    assert "error" in out and "IANA" in out["error"]


def test_a_real_zone_is_accepted():
    out = _svc().save("co1", {"timezone": "Asia/Kolkata"})
    assert out["scheduling"]["timezone"] == "Asia/Kolkata"
    assert out["scheduling"]["configured"] is True


def test_a_working_day_must_end_after_it_starts():
    out = _svc().save("co1", {"timezone": "Asia/Kolkata",
                              "work_start": "18:00", "work_end": "10:00"})
    assert "error" in out


# ── The times that follow ────────────────────────────────────────────────────

def _configured(**over):
    return {"timezone": "Asia/Kolkata", "work_days": [0, 1, 2, 3, 4],
            "work_start": "10:00", "work_end": "18:00", "slot_minutes": 30,
            "lead_time_hours": 24, "horizon_days": 10, "options_offered": 4, **over}


def test_proposed_times_are_inside_the_working_day():
    from zoneinfo import ZoneInfo

    out = _svc(_configured()).propose_slots("co1", duration_minutes=45)
    tz = ZoneInfo("Asia/Kolkata")
    assert out["slots"]
    for iso in out["slots"]:
        local = datetime.fromisoformat(iso).astimezone(tz)
        assert 10 <= local.hour < 18
        assert local.weekday() in (0, 1, 2, 3, 4)


def test_nothing_is_offered_before_the_lead_time():
    """An invitation offering a slot in forty minutes is one nobody can accept."""
    out = _svc(_configured(lead_time_hours=48)).propose_slots("co1")
    earliest = min(datetime.fromisoformat(s) for s in out["slots"])
    assert earliest >= datetime.now(timezone.utc) + timedelta(hours=47)


def test_options_are_spread_rather_than_stacked_in_one_morning():
    """Four options inside one hour is one option with extra steps."""
    out = _svc(_configured(options_offered=4)).propose_slots("co1")
    days = {datetime.fromisoformat(s).date() for s in out["slots"]}
    assert len(days) > 1


def test_a_company_that_works_sunday_to_thursday_is_not_offered_saturday():
    out = _svc(_configured(work_days=[6, 0, 1, 2, 3])).propose_slots("co1")
    for iso in out["slots"]:
        assert datetime.fromisoformat(iso).astimezone(timezone.utc).weekday() != 5


# ── The deadline the company wrote down ──────────────────────────────────────

def _req(sla_days=None):
    step = {"name": "Tech round", "stage": "interviewed"}
    if sla_days:
        step["sla_days"] = sla_days
    return {"id": "req1", "company_id": "co1", "hire_type": "human",
            "role_spec": {"hiring_process": {
                "steps": normalize_steps([{"name": "Screen", "stage": "screened"}, step])["steps"]}}}


def _cand(days_ago, **over):
    entered = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
    return {"id": "c1", "company_id": "co1", "requisition_id": "req1", "kind": "human",
            "stage": "interviewed", "process_step_key": "tech_round",
            "scorecard": {"step_entered_at": {"tech_round": entered}}, **over}


def test_a_step_past_its_own_deadline_is_reported():
    out = HiringProcessService.overdue_by(_cand(6), _req(sla_days=3))
    assert out["overdue_by_days"] == 3
    assert out["step"]["name"] == "Tech round"


def test_a_step_inside_its_deadline_is_not():
    assert HiringProcessService.overdue_by(_cand(1), _req(sla_days=3)) is None


def test_a_step_with_no_deadline_is_never_chased():
    assert HiringProcessService.overdue_by(_cand(60), _req()) is None


def test_a_hold_stops_the_clock():
    """Chasing a hold is nagging somebody about something they chose on purpose."""
    cand = _cand(30, scorecard={
        "step_entered_at": {"tech_round": (datetime.now(timezone.utc)
                                           - timedelta(days=30)).isoformat()},
        "process_steps": {"tech_round": {"outcome": "hold"}}})
    assert HiringProcessService.overdue_by(cand, _req(sla_days=2)) is None


def test_without_an_arrival_time_nothing_is_invented():
    """`updated_at` would measure the last time anyone touched the row - a note, a
    re-parse - which is exactly the number that makes a stalled candidate look attended to."""
    cand = _cand(9)
    cand["scorecard"] = {}
    assert HiringProcessService.overdue_by(cand, _req(sla_days=1)) is None


@pytest.mark.parametrize("stage", ["rejected", "withdrawn"])
def test_people_who_have_left_the_pipeline_are_not_chased(stage):
    cand = _cand(30, stage=stage)
    # current_step returns None for terminal stages, so there is nothing to be late for.
    assert HiringProcessService.overdue_by(cand, _req(sla_days=1)) is None


# ── A working week nobody recorded is not a wall ─────────────────────────────

def test_with_no_hours_recorded_the_companys_own_time_zone_is_used(monkeypatch):
    """A lead who wrote 'can we do a call next week?' got no times, because nobody had
    typed working hours into a form. The company gave its time zone at onboarding; the
    agents keep no hours, and the founder takes meetings whenever."""
    monkeypatch.setattr(HiringSchedulingService, "_company_zone",
                        staticmethod(lambda cid: "Asia/Kolkata"))
    prefs = _svc().get("co1")
    assert prefs["timezone"] == "Asia/Kolkata" and prefs["configured"] is True
    assert prefs["hours_recorded"] is False
    out = _svc().propose_slots("co1")
    assert out.get("slots") and out["timezone"] == "Asia/Kolkata"


def test_hours_an_owner_recorded_are_the_ones_used(monkeypatch):
    monkeypatch.setattr(HiringSchedulingService, "_company_zone",
                        staticmethod(lambda cid: "Asia/Kolkata"))
    prefs = _svc({"timezone": "Europe/London", "work_start": "09:00"}).get("co1")
    assert prefs["timezone"] == "Europe/London" and prefs["hours_recorded"] is True


def test_no_time_zone_anywhere_still_proposes_nothing(monkeypatch):
    monkeypatch.setattr(HiringSchedulingService, "_company_zone", staticmethod(lambda cid: None))
    prefs = _svc().get("co1")
    assert prefs["configured"] is False and prefs["hours_recorded"] is False
    assert _svc().propose_slots("co1")["code"] == "SCHEDULING_NOT_CONFIGURED"
