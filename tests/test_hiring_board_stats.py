"""The five headline numbers on the hiring board, and their week-on-week movement.

The count is the easy half. The delta is where a reporting number goes wrong quietly: a
percentage computed off an empty previous week reads as explosive growth, and a stage
that was never timestamped reads as "no change" when the truth is "never measured". Both
are tested here, because both survive a code review and neither survives a user.
"""

import types
from datetime import datetime, timedelta, timezone

from app.services.hiring.hiring_service import HiringService


def _iso(days_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def _svc(reqs, cands):
    svc = HiringService.__new__(HiringService)
    svc._reqs = types.SimpleNamespace(list_for_company=lambda cid, limit=200: reqs)
    svc._cands = types.SimpleNamespace(list_for_company=lambda cid, limit=2000: cands)
    return svc


def _req(**over):
    return {"id": "r1", "title": "Backend Engineer", "status": "open",
            "created_at": _iso(40), **over}


def _cand(**over):
    return {"id": "c1", "requisition_id": "r1", "stage": "sourced",
            "created_at": _iso(40), "scorecard": {}, **over}


# ── Counts ───────────────────────────────────────────────────────────────────

def test_open_requisitions_excludes_the_ones_nobody_is_hiring_for():
    reqs = [_req(id="a"), _req(id="b", status="filled"), _req(id="c", status="draft"),
            _req(id="d", status="sourcing")]
    out = _svc(reqs, []).board_stats("co")
    assert out["open_requisitions"]["value"] == 2


def test_waiting_review_counts_only_candidates_a_machine_left_for_a_person():
    cands = [
        _cand(id="held", scorecard={"screen": {"score": 3, "awaiting_human": True,
                                               "at": _iso(2)}}),
        _cand(id="passed", scorecard={"screen": {"score": 8, "at": _iso(2)}}),
        _cand(id="untouched"),
    ]
    out = _svc([], cands).board_stats("co")
    assert out["waiting_review"]["value"] == 1


def test_interviews_and_offers_count_the_stage_people_are_standing_in():
    cands = [_cand(id="a", stage="interviewed"), _cand(id="b", stage="interviewed"),
             _cand(id="c", stage="offer"), _cand(id="d", stage="hired")]
    out = _svc([], cands).board_stats("co")
    assert out["interviews"]["value"] == 2
    assert out["offers"]["value"] == 1


# ── Movement ─────────────────────────────────────────────────────────────────

def test_this_week_and_last_week_are_split_on_the_window_boundary():
    cands = [_cand(id="a", created_at=_iso(2)), _cand(id="b", created_at=_iso(5)),
             _cand(id="c", created_at=_iso(9)), _cand(id="d", created_at=_iso(40))]
    apps = _svc([], cands).board_stats("co")["applications"]
    assert apps["value"] == 4
    assert apps["this_period"] == 2
    assert apps["previous_period"] == 1
    assert apps["change"] == 1
    assert apps["change_pct"] == 100.0


def test_growth_from_an_empty_previous_week_has_no_percentage():
    """Three applications after a week of none is the first three, not +300%."""
    cands = [_cand(id=f"c{i}", created_at=_iso(1)) for i in range(3)]
    apps = _svc([], cands).board_stats("co")["applications"]
    assert apps["this_period"] == 3
    assert apps["previous_period"] == 0
    assert apps["change_pct"] is None


def test_a_stage_that_was_never_timestamped_moves_nothing():
    """Rows written before interview timestamps existed must not be dated to now and
    counted into this week."""
    cands = [_cand(id="a", stage="interviewed", scorecard={"interview": {"score": 7}})]
    out = _svc([], cands).board_stats("co")["interviews"]
    assert out["value"] == 1
    assert out["this_period"] == 0
    assert out["previous_period"] == 0


def test_window_length_is_configurable_and_reported_back():
    cands = [_cand(id="a", created_at=_iso(20))]
    out = _svc([], cands).board_stats("co", days=30)
    assert out["period_days"] == 30
    assert out["applications"]["this_period"] == 1


def test_unparseable_timestamps_are_ignored_rather_than_crashing_the_board():
    cands = [_cand(id="a", created_at="not a date"), _cand(id="b", created_at=None)]
    out = _svc([], cands).board_stats("co")["applications"]
    assert out["value"] == 2
    assert out["this_period"] == 0
