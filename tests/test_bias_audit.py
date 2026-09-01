"""Adverse-impact audit of the automatic screen.

A bias report is the one report where being confidently wrong is worse than being silent.
Two ways it goes wrong, and both are tested harder than the formula itself:

  * A rate computed over a handful of people looks exactly like a rate computed over a
    thousand, and gets quoted the same way. Small groups must come back as counts with
    no percentage, saying why.
  * People who did not answer must be counted as unanswered - never dropped, never spread
    across the groups that did answer. A low response rate is a finding about the form,
    and hiding it would make every other number look better than it is.
"""

import types
from datetime import datetime, timedelta, timezone

import pytest

from app.services.company.bias_audit_service import (
    IMPACT_RATIO_FLOOR, MIN_GROUP_FOR_RATE, BiasAuditService,
)


def _iso(days_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def _svc(candidates, demographics=None):
    svc = BiasAuditService.__new__(BiasAuditService)
    svc._cands = types.SimpleNamespace(list_for_company=lambda cid, limit=2000: candidates)
    svc._reqs = types.SimpleNamespace(list_for_company=lambda cid, limit=200: [])
    svc._demographics_for = lambda company_id: demographics or {}
    return svc


def _cand(cid, *, passed=True, stage="screened", days_ago=10):
    """An applicant the automatic screen read and either passed or held."""
    return {
        "id": cid,
        "requisition_id": "r1",
        "stage": stage,
        "created_at": _iso(days_ago),
        "scorecard": {
            "ats": {"passed": passed, "skipped": False, "must_total": 4,
                    "must_matched_count": 4 if passed else 1},
            "screen": {"score": 8 if passed else 3, "by": "tick",
                       **({} if passed else {"awaiting_human": True})},
        },
    }


def _cohort(prefix, n, *, passed_count, group, category="gender"):
    """n applicants of one group, `passed_count` of whom the screen let through."""
    cands, demos = [], {}
    for i in range(n):
        cid = f"{prefix}{i}"
        is_pass = i < passed_count
        cands.append(_cand(cid, passed=is_pass, stage="screened" if is_pass else "sourced"))
        demos[cid] = {category: group}
    return cands, demos


# ── The arithmetic ───────────────────────────────────────────────────────────

def test_selection_rates_are_reported_per_group():
    a, da = _cohort("a", 40, passed_count=32, group="female")     # 80%
    b, db = _cohort("b", 40, passed_count=36, group="male")       # 90%
    out = _svc(a + b, {**da, **db}).report("co")

    point = next(p for p in out["decision_points"] if p["key"] == "ats_gate")
    gender = next(c for c in point["categories"] if c["category"] == "gender")
    rates = {g["group"]: g["selection_rate_pct"] for g in gender["groups"]}
    assert rates == {"female": 80.0, "male": 90.0}
    assert gender["benchmark_rate_pct"] == 90.0


def test_a_group_below_four_fifths_of_the_best_is_flagged():
    a, da = _cohort("a", 50, passed_count=35, group="male")       # 70%
    b, db = _cohort("b", 50, passed_count=20, group="female")     # 40% → ratio 0.57
    out = _svc(a + b, {**da, **db}).report("co")

    flagged = [f for f in out["flagged"] if f["decision_point"] == "ats_gate"]
    assert [f["group"] for f in flagged] == ["female"]
    assert flagged[0]["impact_ratio"] < IMPACT_RATIO_FLOOR


def test_a_group_just_above_the_threshold_is_not_flagged():
    a, da = _cohort("a", 50, passed_count=50, group="male")       # 100%
    b, db = _cohort("b", 50, passed_count=41, group="female")     # 82% → ratio 0.82
    out = _svc(a + b, {**da, **db}).report("co")
    assert out["flagged"] == []


def test_the_report_calls_a_flag_a_signal_not_a_verdict():
    a, da = _cohort("a", 50, passed_count=45, group="male")
    b, db = _cohort("b", 50, passed_count=15, group="female")
    out = _svc(a + b, {**da, **db}).report("co")
    assert "not proof of discrimination" in out["note"]


# ── Refusing to answer ───────────────────────────────────────────────────────

def test_a_group_too_small_to_measure_gets_counts_but_no_rate():
    small, ds = _cohort("s", 5, passed_count=1, group="female")
    big, db = _cohort("b", 40, passed_count=32, group="male")
    out = _svc(small + big, {**ds, **db}).report("co")

    gender = next(c for c in next(p for p in out["decision_points"]
                                  if p["key"] == "ats_gate")["categories"]
                  if c["category"] == "gender")
    female = next(g for g in gender["groups"] if g["group"] == "female")
    assert female["eligible"] == 5
    assert female["selection_rate_pct"] is None
    assert female["impact_ratio"] is None
    assert female["flagged"] is False
    assert str(MIN_GROUP_FOR_RATE) in female["note"]


def test_nobody_large_enough_means_the_category_is_not_reportable():
    cands, demos = _cohort("s", 4, passed_count=2, group="female")
    out = _svc(cands, demos).report("co")
    gender = next(c for c in next(p for p in out["decision_points"]
                                  if p["key"] == "ats_gate")["categories"]
                  if c["category"] == "gender")
    assert gender["reportable"] is False
    assert "withheld on purpose" in gender["note"]


def test_an_audit_with_no_answers_at_all_says_so_rather_than_reporting_nothing():
    cands = [_cand(f"c{i}") for i in range(40)]
    out = _svc(cands, {}).report("co")
    assert out["self_identified"] == 0
    assert "voluntary self-identification" in out["note"]
    assert out["applicants"] == 40


def test_no_applicants_is_not_a_clean_bill_of_health():
    out = _svc([], {}).report("co")
    assert "nothing to audit yet" in out["note"]


# ── Who is counted ───────────────────────────────────────────────────────────

def test_people_who_did_not_answer_are_counted_as_unknown_not_dropped():
    answered, demos = _cohort("a", 35, passed_count=30, group="male")
    silent = [_cand(f"s{i}") for i in range(20)]
    out = _svc(answered + silent, demos).report("co")

    gender = next(c for c in next(p for p in out["decision_points"]
                                  if p["key"] == "ats_gate")["categories"]
                  if c["category"] == "gender")
    unknown = next(g for g in gender["groups"] if g["group"] == "unknown")
    assert unknown["eligible"] == 20
    assert out["applicants"] == 55
    assert out["self_identification_rate_pct"] == pytest.approx(63.6, abs=0.1)


def test_the_unknown_group_is_never_used_as_the_benchmark():
    """Otherwise a company with poor response rates gets a benchmark built out of
    people whose group nobody knows."""
    answered, demos = _cohort("a", 40, passed_count=20, group="female")   # 50%
    silent = [_cand(f"s{i}", passed=True) for i in range(40)]             # 100%, unknown
    out = _svc(answered + silent, demos).report("co")
    gender = next(c for c in next(p for p in out["decision_points"]
                                  if p["key"] == "ats_gate")["categories"]
                  if c["category"] == "gender")
    assert gender["benchmark_rate_pct"] == 50.0
    assert out["flagged"] == []


def test_only_applicants_the_machine_actually_read_are_in_the_screen_denominator():
    read = [_cand(f"r{i}") for i in range(30)]
    by_hand = [{**_cand(f"h{i}"), "scorecard": {"screen": {"score": 7, "by": "owner"}}}
               for i in range(10)]
    out = _svc(read + by_hand, {}).report("co")
    screen = next(p for p in out["decision_points"] if p["key"] == "auto_screen")
    assert screen["eligible"] == 30


def test_human_decision_points_are_shown_but_marked_as_not_automated():
    out = _svc([_cand(f"c{i}") for i in range(5)], {}).report("co")
    automated = {p["key"]: p["automated"] for p in out["decision_points"]}
    assert automated == {"ats_gate": True, "auto_screen": True,
                         "reached_interview": False, "hired": False}


def test_applicants_outside_the_window_are_not_audited():
    recent = [_cand(f"r{i}", days_ago=10) for i in range(5)]
    old = [_cand(f"o{i}", days_ago=400) for i in range(5)]
    out = _svc(recent + old, {}).report("co", days=365)
    assert out["applicants"] == 5
