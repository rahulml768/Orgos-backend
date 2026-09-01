"""Checking the automatic screening against what actually happened.

Nothing had ever checked it, so the claim that it helps rested on the two examples used
to build it. The failure it hides is the one that matters: a filter that quietly scores
good people low does not look broken from the inside - it looks like a quiet week.
"""

from app.services.hiring.screening_accuracy_service import (
    MIN_DECISIONS, ScreeningAccuracyService)


def _svc(candidates):
    svc = ScreeningAccuracyService.__new__(ScreeningAccuracyService)
    svc._reqs = type("R", (), {
        "list_for_company": lambda s, cid, limit=200: [{"id": "req1"}]})()
    svc._cands = type("C", (), {
        "list_for_requisition": lambda s, rid: list(candidates)})()
    return svc


def _cand(stage, *, score=5, by="tick", held=False, name="Someone", cid="c"):
    screen = {"score": score, "by": by, "notes": "because"}
    if held:
        screen["awaiting_human"] = True
    return {"id": cid, "name": name, "stage": stage, "scorecard": {"screen": screen}}


def _many(stage, n, **kw):
    return [_cand(stage, cid=f"c{i}", **kw) for i in range(n)]


# ── What counts as evidence ──────────────────────────────────────────────────

def test_a_humans_own_screen_is_not_evidence_about_the_machine():
    out = _svc([_cand("hired", by="human")] * 20).review("co1")
    assert out["screened_automatically"] == 0
    assert out["decided"] == 0


def test_candidates_still_in_the_pipeline_are_not_counted_as_agreement():
    """They have no outcome yet, and counting them would flatter the number."""
    out = _svc(_many("screened", 20)).review("co1")
    assert out["still_open"] == 20
    assert out["decided"] == 0
    assert out["rate"] is None


# ── The refusal to answer early ──────────────────────────────────────────────

def test_it_will_not_give_a_rate_from_a_handful_of_decisions():
    """A percentage from three decisions is a wrong answer with a decimal point on it,
    and it gets quoted long after the caveat is forgotten."""
    out = _svc(_many("hired", 3)).review("co1")

    assert out["rate"] is None
    assert "not enough" in out["verdict"].lower()
    assert out["decided"] == 3


def test_it_answers_once_there_is_enough():
    out = _svc(_many("hired", MIN_DECISIONS)).review("co1")

    assert out["rate"] == 1.0
    assert "not enough" not in out["verdict"].lower()


# ── The number the whole thing is for ────────────────────────────────────────

def test_someone_scored_low_and_hired_anyway_is_counted_and_named():
    """The expensive direction: nobody ever finds out about the ones it filters out."""
    rows = _many("rejected", MIN_DECISIONS, held=True)
    rows.append(_cand("hired", held=True, score=2, name="Hired Anyway", cid="miss"))
    out = _svc(rows).review("co1")

    assert out["held_but_hired"] == 1
    assert out["missed_people"][0]["name"] == "Hired Anyway"
    assert out["missed_people"][0]["screen_score"] == 2
    assert "expensive" in out["verdict"]


def test_a_pass_the_humans_rejected_is_counted_but_not_alarmed_about():
    """That costs somebody ten minutes reading a CV - a person still looked."""
    rows = _many("rejected", MIN_DECISIONS)          # passed the screen, rejected by people
    out = _svc(rows).review("co1")

    assert out["passed_but_rejected"] == MIN_DECISIONS
    assert out["held_but_hired"] == 0
    assert "expensive" not in out["verdict"]


def test_agreement_counts_both_directions():
    rows = _many("hired", 6) + [
        _cand("rejected", held=True, cid=f"r{i}") for i in range(6)]
    out = _svc(rows).review("co1")

    assert out["passed_and_wanted"] == 6
    assert out["held_and_rejected"] == 6
    assert out["agreed"] == 12
    assert out["rate"] == 1.0


def test_an_offer_counts_as_the_company_wanting_them():
    """The decision was made at the offer; whether they accepted is their choice, not a
    verdict on the screen."""
    out = _svc(_many("offer", MIN_DECISIONS, held=True)).review("co1")
    assert out["held_but_hired"] == MIN_DECISIONS


def test_the_named_misses_carry_what_the_screen_actually_said():
    """Enough to go and look, not a summary that replaces looking."""
    rows = _many("rejected", MIN_DECISIONS, held=True)
    rows.append(_cand("hired", held=True, cid="m"))
    out = _svc(rows).review("co1")

    assert out["missed_people"][0]["screen_said"] == "because"
    assert out["missed_people"][0]["candidate_id"] == "m"
