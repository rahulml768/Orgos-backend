"""The hiring tick: what it is allowed to move, and what it must leave alone.

A scheduled job that writes stages is only safe because of where it refuses to write, so
these tests are mostly about refusals - the empty profile it will not score, the person it
will not reject, the recruiter's decision it will not overwrite, and the approval gate it
never reaches.
"""

import json

import pytest

from app.services.hiring.hiring_tick_service import MAX_ATTEMPTS, HiringTick


def _tick(*, candidates, reqs=None, verdict=None, live=None):
    """A HiringTick with every repository and the model stubbed - no DB, no network."""
    candidates = [dict(c) for c in candidates]
    reqs = list(reqs or [{"id": "req1", "title": "Support Lead", "status": "open",
                          "hire_type": "human", "role_spec": {"mission": "own support"}}])
    tick = HiringTick()
    calls = {"screen": [], "interview": [], "patch": [], "asked": 0, "tested": [],
             "queries": 0}

    def waiting_at(company_id, stage, limit=50):
        calls["queries"] += 1
        return [c for c in candidates if c.get("stage") == stage][:limit]

    def companies_with_waiting(stages):
        calls["queries"] += 1
        return list(dict.fromkeys(c["company_id"] for c in candidates
                                  if c.get("stage") in stages))

    def get_by_id(cid):
        return next((c for c in candidates if c["id"] == cid), None)

    def patch(cid, data):
        row = get_by_id(cid)
        row.update(data)
        calls["patch"].append((cid, data))
        return row

    def screen_candidate(cid, *, score, passed, notes="", by="human", ats=None):
        calls["screen"].append({"id": cid, "score": score, "passed": passed,
                                "notes": notes, "by": by, "ats": ats})
        row = get_by_id(cid)
        row["stage"] = "screened" if passed else "rejected"
        if ats:
            sc = dict(row.get("scorecard") or {})
            sc["ats"] = ats
            row["scorecard"] = sc

    def interview_candidate(cid, *, score, passed, notes="", evidence=None):
        calls["interview"].append({"id": cid, "score": score, "passed": passed,
                                   "notes": notes, "evidence": evidence or {}})
        get_by_id(cid)["stage"] = "interviewed" if passed else "rejected"

    def ask(instruction, system=None):
        calls["asked"] += 1
        if "Write ONE realistic task" in instruction:
            return "Handle an angry customer whose order never arrived."
        return json.dumps(verdict) if verdict is not None else ""

    def list_for_company(company_id, limit=200):
        calls["queries"] += 1
        return reqs

    tick._cands.waiting_at = waiting_at
    tick._cands.companies_with_waiting = companies_with_waiting
    tick._cands.get_by_id = get_by_id
    tick._cands.patch = patch
    tick._reqs.list_for_company = list_for_company
    tick._hiring.screen_candidate = screen_candidate
    tick._hiring.interview_candidate = interview_candidate
    tick._hiring.live_test_external_candidate = lambda cid, task: (
        calls["tested"].append(cid) or dict(live or {"ran": False}))
    tick._ask = ask
    return tick, candidates, calls


def _person(**over):
    row = {"id": "c1", "company_id": "co1", "requisition_id": "req1", "kind": "human",
           "stage": "sourced", "name": "Real Applicant", "scorecard": {},
           "profile": {"resume_text": "Six years running a support desk for a payments company, "
                                      "hired and trained four people, owned the escalation path."}}
    row.update(over)
    return row


# ── What it moves ────────────────────────────────────────────────────────────

def test_a_waiting_applicant_is_screened_without_anyone_asking():
    tick, cands, calls = _tick(candidates=[_person()],
                               verdict={"score": 8, "pass": True, "reasons": "Ran the desk."})
    counts = tick.run_for_all_companies()

    assert calls["screen"][0]["passed"] is True
    assert cands[0]["stage"] == "screened"
    assert counts["advanced"] == 1


def test_every_screen_records_that_a_machine_did_it():
    """Read two ways on purpose: the note tells a person reading the scorecard, and the
    field tells the accuracy review, which cannot go fishing in prose for it."""
    tick, _, calls = _tick(candidates=[_person()],
                           verdict={"score": 8, "pass": True, "reasons": "Ran the desk."})
    tick.run_for_all_companies()

    assert "automatically" in calls["screen"][0]["notes"].lower()
    assert calls["screen"][0]["by"] == "tick"


# ── What it refuses to move ──────────────────────────────────────────────────

def test_a_person_who_fails_the_screen_is_not_rejected_by_the_tick():
    """The screen is recorded so nobody re-reads the resume - the decision still waits."""
    tick, cands, calls = _tick(candidates=[_person()],
                               verdict={"score": 3, "pass": False, "reasons": "No overlap."})
    counts = tick.run_for_all_companies()

    assert calls["screen"] == []             # never routed through the rejecting path
    assert cands[0]["stage"] == "sourced"    # still visible to a human
    assert cands[0]["scorecard"]["screen"]["score"] == 3      # but not re-read from zero
    assert cands[0]["scorecard"]["screen"]["awaiting_human"] is True
    assert counts["held"] == 1


def test_an_agent_that_fails_the_screen_is_rejected():
    """An agent is a product, and a weak capability match is a fact about it."""
    tick, cands, calls = _tick(
        candidates=[_person(kind="external_agent", profile={"capabilities": "writes poetry, "
                                                            "no support or ticketing experience"})],
        verdict={"score": 2, "pass": False, "reasons": "Wrong capability."})
    tick.run_for_all_companies()

    assert calls["screen"][0]["passed"] is False
    assert cands[0]["stage"] == "rejected"


def test_somebody_already_held_is_not_screened_again_every_tick():
    """The screen is done and the stage deliberately did not move. Re-reading them every
    thirty minutes bills for the same verdict forever - and how long they have been waiting
    on a person is the thing this most needs to surface."""
    held = _person(scorecard={"screen": {"score": 3, "awaiting_human": True}})
    tick, cands, calls = _tick(candidates=[held],
                               verdict={"score": 3, "pass": False, "reasons": "no"})
    counts = tick.run_for_all_companies()

    assert calls["asked"] == 0
    assert counts["waiting_on_a_person"] == 1
    assert cands[0]["stage"] == "sourced"


def test_an_empty_profile_is_never_scored():
    """Nothing to read is not a bad candidate, and a score with no evidence is invented."""
    tick, cands, calls = _tick(candidates=[_person(profile={})],
                               verdict={"score": 1, "pass": False, "reasons": "Nothing here."})
    counts = tick.run_for_all_companies()

    assert calls["asked"] == 0               # the model was never even asked
    assert cands[0]["stage"] == "sourced"
    assert counts["skipped"] == 1


def test_a_recruiters_decision_is_not_overwritten():
    """Judging takes seconds; a human may act inside them, and theirs is the real call."""
    tick, cands, calls = _tick(candidates=[_person()],
                               verdict={"score": 9, "pass": True, "reasons": "Strong."})
    original_ask = tick._ask

    def ask_then_someone_acts(instruction, system=None):
        out = original_ask(instruction, system)
        cands[0]["stage"] = "rejected"       # a recruiter moves them mid-judgement
        return out

    tick._ask = ask_then_someone_acts
    tick.run_for_all_companies()

    assert calls["screen"] == []
    assert cands[0]["stage"] == "rejected"


def test_candidates_of_a_closed_requisition_are_left_alone():
    tick, cands, calls = _tick(
        candidates=[_person()],
        reqs=[{"id": "req1", "title": "Support Lead", "status": "filled", "role_spec": {}}],
        verdict={"score": 9, "pass": True, "reasons": "Strong."})
    tick.run_for_all_companies()

    assert calls["asked"] == 0
    assert cands[0]["stage"] == "sourced"


def test_the_tick_never_reaches_the_offer_stage():
    """Past `interviewed` every stage is a commitment behind an approval gate."""
    tick, cands, calls = _tick(
        candidates=[_person(stage="interviewed")],
        verdict={"score": 9, "pass": True, "reasons": "Strong."})
    tick.run_for_all_companies()

    assert calls["asked"] == 0
    assert calls["patch"] == []
    assert cands[0]["stage"] == "interviewed"


# ── When the judgement itself is unusable ────────────────────────────────────

@pytest.mark.parametrize("bad", [
    {"score": 44, "pass": True, "reasons": "off the scale"},
    {"score": 7, "pass": True, "reasons": ""},
    {"pass": True, "reasons": "no score at all"},
])
def test_an_unusable_verdict_moves_nobody(bad):
    """A parse that happened to succeed is not a judgement."""
    tick, cands, calls = _tick(candidates=[_person()], verdict=bad)
    counts = tick.run_for_all_companies()

    assert calls["screen"] == []
    assert cands[0]["stage"] == "sourced"
    assert counts["failed"] == 1


def test_it_stops_retrying_and_says_so():
    """Retrying an unreadable profile every thirty minutes forever is a bill with no outcome."""
    tick, cands, _ = _tick(candidates=[_person(scorecard={"auto": {"attempts": MAX_ATTEMPTS}})],
                           verdict={"score": 8, "pass": True, "reasons": "Strong."})
    counts = tick.run_for_all_companies()

    assert counts["skipped"] == 1

    # and the attempt before that one is what leaves the note behind
    tick2, cands2, _ = _tick(
        candidates=[_person(scorecard={"auto": {"attempts": MAX_ATTEMPTS - 1}})], verdict=None)
    tick2.run_for_all_companies()
    assert cands2[0]["scorecard"]["auto"]["needs_human"]


# ── Cost ─────────────────────────────────────────────────────────────────────

def test_a_tick_with_nothing_to_do_costs_one_query():
    """A single round trip to this database measures around a second.

    Asking each company in turn whether it had work spent most of ten seconds, every
    thirty minutes, to find out that nobody was waiting.
    """
    tick, _, calls = _tick(candidates=[_person(stage="hired")])
    counts = tick.run_for_all_companies()

    assert calls["queries"] == 1
    assert calls["asked"] == 0
    # Nothing happened, whatever the counters happen to be called - asserting the exact
    # dict made this fail the day a counter was added, for a reason unrelated to cost.
    assert not any(counts.values())


def test_only_companies_with_somebody_waiting_are_worked():
    """The candidates already know which companies matter, so they are asked, not the
    company list - a company with nobody waiting costs nothing at all."""
    tick, _, calls = _tick(
        candidates=[_person(id="c1", company_id="co1"),
                    _person(id="c2", company_id="co2", stage="hired")],
        verdict={"score": 8, "pass": True, "reasons": "Strong."})
    tick.run_for_all_companies()

    worked = {c["id"] for c in calls["screen"]}
    assert worked == {"c1"}


def test_one_tick_cannot_spend_more_than_its_budget():
    """An import of 500 must not become 500 model calls in a single pass."""
    tick, _, calls = _tick(candidates=[_person(id=f"c{i}") for i in range(60)],
                           verdict={"score": 8, "pass": True, "reasons": "Strong."})
    tick.run_for_company("co1", budget=5)

    assert calls["asked"] == 5


# ── The agent live test ──────────────────────────────────────────────────────

def test_an_agent_is_judged_on_what_it_produced_not_what_it_claims():
    tick, cands, calls = _tick(
        candidates=[_person(kind="external_agent", stage="screened")],
        live={"ran": True, "ok": True, "output": "I would apologise, refund, and trace the parcel."},
        verdict={"score": 8, "pass": True, "reasons": "Concrete and on-task."})
    tick.run_for_all_companies()

    assert calls["tested"] == ["c1"]
    assert calls["interview"][0]["passed"] is True
    assert calls["interview"][0]["evidence"]["output"]
    assert cands[0]["stage"] == "interviewed"


def test_a_failed_live_test_is_the_evidence():
    """An agent that cannot run its own role's task now will not run one once paid for."""
    tick, cands, calls = _tick(
        candidates=[_person(kind="external_agent", stage="screened")],
        live={"ran": True, "ok": False, "error": "endpoint timed out"})
    tick.run_for_all_companies()

    assert calls["interview"][0]["passed"] is False
    assert "timed out" in calls["interview"][0]["notes"]
    assert cands[0]["stage"] == "rejected"


def test_an_agent_with_no_endpoint_is_left_for_a_human():
    """No endpoint means no evidence, and evidence is the whole reason this stage exists."""
    tick, cands, calls = _tick(
        candidates=[_person(kind="external_agent", stage="screened")],
        live={"ran": False, "error": "no endpoint configured"})
    tick.run_for_all_companies()

    assert calls["interview"] == []
    assert cands[0]["stage"] == "screened"


def test_a_person_at_screened_is_never_auto_interviewed():
    """A person has to meet a person."""
    tick, cands, calls = _tick(candidates=[_person(stage="screened")],
                               verdict={"score": 9, "pass": True, "reasons": "Strong."})
    tick.run_for_all_companies()

    assert calls["interview"] == []
    assert calls["asked"] == 0
    assert cands[0]["stage"] == "screened"


def test_ats_must_miss_auto_rejects_without_llm(monkeypatch):
    """Hard checklist fail - no AI screen, candidate rejected with ATS notes."""
    monkeypatch.setattr(
        "app.services.hiring.ats_skills_screen.llm_adjacent_covers",
        lambda *a, **k: {},
    )
    tick, cands, calls = _tick(
        candidates=[_person()],
        reqs=[{"id": "req1", "title": "Backend Engineer", "status": "open",
               "hire_type": "human",
               "role_spec": {"must_haves": ["Kubernetes", "Go"],
                             "nice_to_haves": ["Rust"]}}],
        verdict={"score": 9, "pass": True, "reasons": "Should not be asked."},
    )
    counts = tick.run_for_all_companies()

    assert calls["asked"] == 0
    assert calls["screen"][0]["passed"] is False
    assert calls["screen"][0]["by"] == "ats"
    assert "Kubernetes" in calls["screen"][0]["notes"]
    assert cands[0]["stage"] == "rejected"
    assert counts["screened"] == 1


def test_ats_must_pass_still_runs_ai_screen(monkeypatch):
    monkeypatch.setattr(
        "app.services.hiring.ats_skills_screen.llm_adjacent_covers",
        lambda *a, **k: {},
    )
    tick, cands, calls = _tick(
        candidates=[_person(profile={
            "resume_text": "Six years Go and Kubernetes in production payments support."
        })],
        reqs=[{"id": "req1", "title": "Backend Engineer", "status": "open",
               "hire_type": "human",
               "role_spec": {"must_haves": ["Kubernetes", "Go"],
                             "nice_to_haves": ["Rust"]}}],
        verdict={"score": 8, "pass": True, "reasons": "Strong platform experience."},
    )
    counts = tick.run_for_all_companies()

    assert calls["asked"] == 1
    assert calls["screen"][0]["passed"] is True
    assert calls["screen"][0]["by"] == "tick"
    assert calls["screen"][0]["ats"]["matched_must"] == ["Kubernetes", "Go"]
    assert cands[0]["stage"] == "screened"
    assert counts["advanced"] == 1
