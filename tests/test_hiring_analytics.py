"""Hiring funnel analytics.

The risk in a reporting file is not a crash - it is a number that looks authoritative and
isn't. So most of these tests are about restraint: that a median built from two rows says
it came from two rows, that a candidate whose hire was never timestamped is declared
rather than quietly given a plausible date, and that a rate over nothing is None and not
zero.
"""

import types
from datetime import datetime, timedelta, timezone

import pytest

from app.services.hiring.hiring_analytics_service import HiringAnalyticsService

def _iso(days_ago: float) -> str:
    """Relative to the real clock, because the service measures idle time against it -
    a fixed date here would make 'stalled for 40 days' drift by a day per day."""
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def _svc(reqs, candidates):
    svc = HiringAnalyticsService.__new__(HiringAnalyticsService)
    svc._reqs = types.SimpleNamespace(
        list_for_company=lambda cid, limit=200: [r for r in reqs if r.get("company_id") == cid],
    )
    svc._cands = types.SimpleNamespace(
        list_for_requisition=lambda rid, stage=None: [c for c in candidates
                                                      if c.get("requisition_id") == rid],
    )
    return svc


def _req(**over):
    return {"id": "r1", "company_id": "c1", "title": "Backend Engineer",
            "status": "open", "created_at": _iso(60), **over}


def _cand(**over):
    return {"id": "cand1", "requisition_id": "r1", "stage": "sourced",
            "source": "careers", "created_at": _iso(30), "updated_at": _iso(1),
            "scorecard": {}, **over}


def _hired(days_to_hire: float, applied_days_ago: float = 30, **over):
    """A candidate who went all the way, with every stage timestamped."""
    applied = applied_days_ago
    return _cand(
        stage="onboarded", created_at=_iso(applied),
        scorecard={
            "screen": {"at": _iso(applied - days_to_hire * 0.25)},
            "interview": {"at": _iso(applied - days_to_hire * 0.5)},
            "offer": {"at": _iso(applied - days_to_hire * 0.75)},
            "deploy": {"at": _iso(applied - days_to_hire)},
        },
        **over)


# ── Funnel ───────────────────────────────────────────────────────────────────

def test_the_funnel_counts_what_happened_not_where_people_are_sitting():
    """A hired candidate was screened and interviewed; a rejected one still went through
    whatever stages happened before the rejection."""
    svc = _svc([_req()], [
        _cand(id="a", stage="sourced"),
        _cand(id="b", stage="rejected", scorecard={"screen": {"at": _iso(20)}}),
        _cand(id="c", stage="rejected",
              scorecard={"screen": {"at": _iso(20)}, "interview": {"at": _iso(15)}}),
        _hired(10, id="d"),
    ])
    steps = {s["stage"]: s for s in svc.report("c1")["funnel"]["steps"]}

    assert steps["applied"]["count"] == 4
    assert steps["screened"]["count"] == 3     # everyone but the untouched one
    assert steps["interviewed"]["count"] == 2
    assert steps["offered"]["count"] == 1
    assert steps["hired"]["count"] == 1


def test_conversion_is_measured_from_the_step_before():
    svc = _svc([_req()], [
        _cand(id="a", scorecard={"screen": {"at": _iso(20)}}),
        _cand(id="b", scorecard={"screen": {"at": _iso(20)}}),
        _cand(id="c"), _cand(id="d"),
    ])
    steps = {s["stage"]: s for s in svc.report("c1")["funnel"]["steps"]}

    assert steps["screened"]["from_previous_pct"] == 50.0
    assert steps["applied"]["from_previous_pct"] is None     # nothing comes before it
    assert steps["interviewed"]["from_previous_pct"] == 0.0


def test_the_biggest_drop_is_the_one_worth_acting_on():
    svc = _svc([_req()], [
        *[_cand(id=f"s{i}", scorecard={"screen": {"at": _iso(20)}}) for i in range(10)],
        *[_cand(id=f"x{i}") for i in range(2)],
    ])
    drop = svc.report("c1")["funnel"]["biggest_drop"]

    # Ten were screened, none interviewed - that leg loses more than applied→screened.
    assert drop["from"] == "screened" and drop["to"] == "interviewed"
    assert drop["lost"] == 10


def test_an_empty_pipeline_reports_nothing_rather_than_zeroes_that_look_like_facts():
    svc = _svc([_req()], [])
    funnel = svc.report("c1")["funnel"]

    assert all(s["count"] == 0 for s in funnel["steps"])
    # A percentage of nothing is not 0% - it is unknown.
    assert all(s["from_previous_pct"] is None for s in funnel["steps"])
    assert funnel["biggest_drop"] is None


# ── Time to hire ─────────────────────────────────────────────────────────────

def test_time_to_hire_is_measured_end_to_end():
    svc = _svc([_req()], [_hired(20, id="a"), _hired(10, id="b")])
    tth = svc.report("c1")["time_to_hire"]

    assert tth["median_days"] == 15.0
    assert tth["fastest_days"] == 10.0 and tth["slowest_days"] == 20.0
    assert tth["measured_hires"] == 2 and tth["not_measurable"] == 0


def test_a_hire_with_no_timestamp_is_declared_not_quietly_estimated():
    """Pipelines that ran before deploy carried a timestamp must not be given a
    plausible date - the count of what could not be measured is the honest answer."""
    svc = _svc([_req()], [
        _hired(10, id="a"),
        _cand(id="b", stage="deployed", scorecard={}),          # hired, never timestamped
    ])
    tth = svc.report("c1")["time_to_hire"]

    assert tth["measured_hires"] == 1
    assert tth["not_measurable"] == 1
    assert tth["median_days"] == 10.0        # the untimestamped one did not move it


def test_no_hires_yet_means_no_number():
    svc = _svc([_req()], [_cand(id="a"), _cand(id="b", stage="rejected")])
    tth = svc.report("c1")["time_to_hire"]

    assert tth["median_days"] is None
    assert tth["measured_hires"] == 0
    assert all(leg["median_days"] is None for leg in tth["stages"].values())


def test_each_leg_reports_its_own_sample_size():
    svc = _svc([_req()], [
        _hired(20, id="a"),
        # Hired, but skipped the interview stage entirely - that leg has one sample fewer.
        _cand(id="b", stage="onboarded", created_at=_iso(30),
              scorecard={"screen": {"at": _iso(25)}, "offer": {"at": _iso(15)},
                         "deploy": {"at": _iso(10)}}),
    ])
    stages = svc.report("c1")["time_to_hire"]["stages"]

    assert stages["to_screen"]["measured"] == 2
    assert stages["to_interview"]["measured"] == 1
    assert stages["to_hire"]["measured"] == 2


def test_a_backwards_timestamp_is_dropped_rather_than_counted_as_negative():
    svc = _svc([_req()], [
        _cand(id="a", stage="onboarded", created_at=_iso(10),
              scorecard={"screen": {"at": _iso(20)},          # before they applied
                         "deploy": {"at": _iso(5)}}),
    ])
    stages = svc.report("c1")["time_to_hire"]["stages"]
    assert stages["to_screen"]["measured"] == 0


# ── Source effectiveness ─────────────────────────────────────────────────────

def test_sources_are_ranked_by_hires_not_by_volume():
    svc = _svc([_req()], [
        *[_cand(id=f"c{i}", source="careers") for i in range(10)],
        _hired(10, id="ref1", source="referral"),
        _hired(12, id="ref2", source="referral"),
    ])
    sources = svc.report("c1")["sources"]

    # Ten applicants and no hires is a cost; two applicants and two hires is the channel.
    assert sources[0]["source"] == "referral"
    assert sources[0]["hired"] == 2 and sources[0]["hire_rate_pct"] == 100.0
    assert sources[1]["source"] == "careers"
    assert sources[1]["applied"] == 10 and sources[1]["hire_rate_pct"] == 0.0


def test_a_candidate_with_no_source_is_labelled_not_dropped():
    svc = _svc([_req()], [_cand(id="a", source=None)])
    assert [s["source"] for s in svc.report("c1")["sources"]] == ["unknown"]


# ── Stalls ───────────────────────────────────────────────────────────────────

def test_a_requisition_nobody_has_touched_is_surfaced():
    svc = _svc([_req(), _req(id="r2", title="Busy Role")], [
        _cand(id="a", requisition_id="r1", updated_at=_iso(40)),
        _cand(id="b", requisition_id="r2", updated_at=_iso(1)),
    ])
    stalls = svc.report("c1")["stalls"]

    assert [s["title"] for s in stalls] == ["Backend Engineer"]
    assert stalls[0]["idle_days"] == 40.0


def test_a_filled_requisition_is_not_a_stall():
    svc = _svc([_req(status="filled")], [_cand(id="a", updated_at=_iso(90))])
    assert svc.report("c1")["stalls"] == []


# ── Scoping ──────────────────────────────────────────────────────────────────

def test_another_companys_pipeline_is_never_counted():
    svc = _svc([_req(), _req(id="r9", company_id="c2")],
               [_cand(id="a"), _cand(id="b", requisition_id="r9")])
    assert svc.report("c1")["candidates"] == 1


def test_a_report_can_be_narrowed_to_one_role():
    svc = _svc([_req(), _req(id="r2", title="Other")],
               [_cand(id="a"), _cand(id="b", requisition_id="r2")])
    out = svc.report("c1", requisition_id="r2")

    assert out["requisitions"] == 1 and out["candidates"] == 1


@pytest.mark.parametrize("bad", ["", "not-a-date", None, 12345])
def test_an_unreadable_timestamp_never_crashes_the_report(bad):
    svc = _svc([_req(created_at=bad)],
               [_cand(id="a", created_at=bad, updated_at=bad, stage="onboarded",
                      scorecard={"deploy": {"at": bad}})])
    out = svc.report("c1")

    assert out["time_to_hire"]["not_measurable"] == 1
    assert out["time_to_hire"]["median_days"] is None
