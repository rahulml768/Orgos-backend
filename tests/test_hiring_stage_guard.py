"""A candidate cannot jump over a stage that never happened.

An offer to somebody nobody interviewed is not a fast pipeline - it is a record of a
decision that was never taken, and once written no report built on it can be corrected,
because nobody can see which step is missing. Sales has had this guard since its pipeline
was built; hiring wrote stages straight into the row.
"""

import pytest

from app.repositories.candidate_repository import stage_refusal
from app.services.hiring.hiring_service import HiringService


def _svc(candidate):
    svc = HiringService.__new__(HiringService)
    store = dict(candidate)
    written = []

    class Cands:
        def get_by_id(self, cid):
            return dict(store) if cid == store["id"] else None

        def patch(self, cid, data):
            written.append(data)
            store.update(data)
            return dict(store)

    svc._cands = Cands()
    svc._reqs = type("R", (), {"get_by_id": lambda s, i: {"id": i, "title": "QA"},
                               "set_status": lambda s, i, st: None})()
    return svc, store, written


def _cand(**over):
    row = {"id": "c1", "company_id": "co1", "requisition_id": "req1", "kind": "human",
           "stage": "sourced", "name": "A Person", "scorecard": {}}
    row.update(over)
    return row


# ── The rule ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("current,target", [
    ("sourced", "interviewed"),
    ("sourced", "offer"),
    ("sourced", "hired"),
    ("screened", "offer"),
    ("interviewed", "deployed"),
])
def test_a_skipped_stage_is_named_in_the_refusal(current, target):
    why = stage_refusal(current, target)
    assert why and "never happened" in why


@pytest.mark.parametrize("current,target", [
    ("sourced", "screened"),
    ("screened", "interviewed"),
    ("interviewed", "offer"),
    ("offer", "hired"),
    ("hired", "deployed"),
    ("deployed", "onboarded"),
])
def test_one_step_forward_is_always_allowed(current, target):
    assert stage_refusal(current, target) is None


@pytest.mark.parametrize("current", ["sourced", "screened", "interviewed", "offer", "hired"])
def test_anyone_can_be_rejected_or_withdraw_from_anywhere(current):
    """People say no at every stage, and a vendor's agent can fail the moment it runs."""
    assert stage_refusal(current, "rejected") is None
    assert stage_refusal(current, "withdrawn") is None


def test_going_backwards_is_allowed():
    """An offer gets pulled back for another round; a reference falls over."""
    assert stage_refusal("offer", "interviewed") is None


def test_reconsidering_a_rejected_candidate_starts_them_over():
    assert stage_refusal("rejected", "screened") is None
    assert stage_refusal("rejected", "offer") is not None


def test_a_native_agent_is_not_held_to_a_pipeline_built_for_candidates():
    """It is built to a spec, not selected from a field - add, offer, deploy really is
    the whole sequence, and refusing it would refuse a correct one."""
    assert stage_refusal("sourced", "offer", kind="native_agent") is None
    assert stage_refusal("sourced", "offer", kind="human") is not None
    assert stage_refusal("sourced", "offer", kind="external_agent") is not None


# ── Through the service ──────────────────────────────────────────────────────

def test_an_offer_to_someone_nobody_interviewed_is_refused():
    svc, store, written = _svc(_cand(stage="sourced"))
    out = svc.make_offer("c1", terms={})

    assert out["error"] and "never happened" in out["error"]
    assert store["stage"] == "sourced"       # nothing was written
    assert written == []


def test_the_refusal_says_which_steps_are_missing():
    svc, _, _ = _svc(_cand(stage="sourced"))
    out = svc.make_offer("c1", terms={})

    assert "screened" in out["error"] and "interviewed" in out["error"]
    assert out["stage"] == "sourced"         # where they actually are


def test_the_legal_move_still_goes_through():
    svc, store, _ = _svc(_cand(stage="interviewed"))
    out = svc.make_offer("c1", terms={"comp": "given by the owner"})

    assert not out.get("error")
    assert store["stage"] == "offer"


def test_a_native_agent_reaches_its_offer_without_a_screen():
    svc, store, _ = _svc(_cand(stage="sourced", kind="native_agent"))
    out = svc.make_offer("c1", terms={})

    assert not out.get("error")
    assert store["stage"] == "offer"


def test_hiring_someone_who_was_never_offered_is_refused():
    svc, store, _ = _svc(_cand(stage="screened"))
    out = svc.mark_hired("c1")

    assert out["error"]
    assert store["stage"] == "screened"


def test_onboarding_before_deploy_is_refused():
    svc, store, _ = _svc(_cand(stage="hired"))
    out = svc.onboard_hire("c1", ramp_plan="week one")

    assert out["error"]
    assert store["stage"] == "hired"


# ── The backstop underneath ──────────────────────────────────────────────────

def test_the_repository_refuses_even_when_nobody_checked_first(monkeypatch):
    """A guard any caller can route around only guards the ones that remember it."""
    from app.repositories.candidate_repository import CandidateRepository

    repo = CandidateRepository.__new__(CandidateRepository)
    repo.get_by_id = lambda cid: {"id": cid, "stage": "sourced", "kind": "human"}
    repo._db = type("DB", (), {
        "table": lambda s, t: (_ for _ in ()).throw(
            AssertionError("the write reached the database"))})()

    assert repo.patch("c1", {"stage": "offer"}) is None
