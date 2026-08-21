"""The spine holds; the steps are theirs.

The whole point of putting a company's own steps on a fixed spine is that both halves keep
working: their process can be any shape, and everything built on the stages - the funnel,
the audit, the guard that refuses an offer to someone nobody interviewed - keeps meaning
what it meant. These tests hold the two halves apart, because the failure mode is always
one of them quietly swallowing the other.
"""

import pytest

from app.repositories.candidate_repository import stage_refusal
from app.services.hiring.process import (
    CONFIGURABLE_STAGES, HiringProcessService, normalize_steps, stages_in_use,
)


def _steps(*pairs):
    return [{"name": n, "stage": s} for n, s in pairs]


# ── Validation ────────────────────────────────────────────────────────────────

def test_every_step_must_name_a_spine_stage():
    out = normalize_steps([{"name": "Vibe check", "stage": "vibes"}])
    assert out["steps"] == []
    assert any("vibe check" in e.lower() for e in out["errors"])


def test_several_steps_may_share_one_stage():
    out = normalize_steps(_steps(("Take-home", "interviewed"),
                                 ("Panel", "interviewed"),
                                 ("Founder call", "interviewed")))
    assert [s["name"] for s in out["steps"]] == ["Take-home", "Panel", "Founder call"]
    assert {s["stage"] for s in out["steps"]} == {"interviewed"}


def test_steps_out_of_spine_order_are_sorted_not_rejected():
    out = normalize_steps(_steps(("Offer", "offer"), ("Screen", "screened")))
    assert [s["name"] for s in out["steps"]] == ["Screen", "Offer"]
    assert out["reordered"] is True
    assert out["errors"] == []


def test_duplicate_names_get_distinct_keys():
    out = normalize_steps(_steps(("Interview", "interviewed"), ("Interview", "interviewed")))
    keys = [s["key"] for s in out["steps"]]
    assert len(set(keys)) == 2


def test_interview_detail_is_kept_only_where_it_means_something():
    out = normalize_steps([
        {"name": "Panel", "stage": "interviewed",
         "interview": {"mode": "Panel", "duration_minutes": 60, "panel": "Ana, Bo",
                       "focus": "system design"}},
        {"name": "Offer", "stage": "offer", "interview": {"mode": "Panel"}},
    ])
    panel, offer = out["steps"]
    assert panel["interview"]["panel"] == ["Ana", "Bo"]
    assert panel["interview"]["focus"] == "system design"
    assert "interview" not in offer


def test_a_process_of_one_step_is_allowed():
    assert len(normalize_steps(_steps(("Founder call", "interviewed")))["steps"]) == 1


# ── Who runs a step ──────────────────────────────────────────────────────────
# A type alone can be printed and nothing else: to RUN a step you need the agent, and to
# chase one you need the person holding it.

def test_the_owner_carries_an_identity_not_just_a_type():
    out = normalize_steps([
        {"name": "Tech screen", "stage": "interviewed",
         "owner": {"type": "agent", "agent_role": "technical_interviewer"}},
        {"name": "Manager round", "stage": "interviewed",
         "owner": {"type": "human", "owner_role": "Engineering Manager"}},
    ])
    agent, manager = out["steps"]
    assert agent["owner"] == {"type": "agent", "agent_role": "technical_interviewer"}
    assert manager["owner"] == {"type": "human", "human_role": "Engineering Manager"}


def test_the_older_plain_string_owner_still_loads():
    """Processes saved by the first version of the form must keep working."""
    out = normalize_steps([{"name": "Screen", "stage": "screened", "owner": "ai"}])
    assert out["steps"][0]["owner"] == {"type": "agent"}


def test_an_unknown_owner_type_falls_back_to_a_person():
    """Nobody is assigned work by a typo - and if the AI is not named, we are not it."""
    out = normalize_steps([{"name": "Screen", "stage": "screened", "owner": {"type": "robot"}}])
    assert out["steps"][0]["owner"]["type"] == "human"


# ── Automation: only what exists, and nothing to a candidate unasked ─────────

def test_a_step_can_only_name_actions_that_exist():
    """Config referencing a capability nobody built reads as automation and behaves as
    silence - and the first to notice is a candidate who was never contacted."""
    out = normalize_steps([{"name": "Screen", "stage": "screened",
                            "on_enter": ["send_whatsapp"]}])
    assert out["steps"] == [] or "on_enter" not in out["steps"][0]
    assert any("send_whatsapp" in e for e in out["errors"])


def test_an_action_cannot_be_hung_on_the_wrong_hook():
    out = normalize_steps([{"name": "Panel", "stage": "interviewed",
                            "on_enter": ["request_scorecards"]}])
    assert "on_enter" not in out["steps"][0]
    assert any("on_exit" in e for e in out["errors"])


def test_real_actions_survive_validation():
    out = normalize_steps([{"name": "Panel", "stage": "interviewed",
                            "on_enter": ["notify_owner", "request_interview_slots"],
                            "on_exit": ["request_scorecards"]}])
    step = out["steps"][0]
    assert step["on_enter"] == ["notify_owner", "request_interview_slots"]
    assert step["on_exit"] == ["request_scorecards"]
    assert out["errors"] == []


def test_everything_a_candidate_can_see_needs_a_person_first():
    """A wrong internal task is closed. A wrong message about someone's job application
    cannot be recalled."""
    from app.services.hiring.automation import STEP_ACTIONS

    gated = {a.key for a in STEP_ACTIONS.values() if a.candidate_facing}
    assert "notify_candidate" in gated
    assert all(not STEP_ACTIONS[k].candidate_facing
               for k in ("notify_owner", "request_interview_slots", "request_scorecards"))


def test_the_catalog_a_ui_offers_is_the_one_the_validator_enforces():
    from app.services.hiring.automation import action_catalog

    for entry in action_catalog():
        out = normalize_steps([{"name": "Step", "stage": "interviewed",
                                entry["hooks"][0]: [entry["key"]]}])
        assert out["errors"] == [], entry["key"]


# ── Branching, where it differs from the list ────────────────────────────────

def test_failing_ends_the_application_unless_the_process_says_otherwise():
    from app.services.hiring.process import HiringProcessService as P

    plain = normalize_steps(_steps(("Panel", "interviewed")))["steps"][0]
    assert P.transition_target(plain, failed=True) == "rejected"
    assert P.transition_target(plain, failed=False) is None    # None = "the next step"


def test_a_transition_pointing_at_a_step_that_does_not_exist_is_refused():
    out = normalize_steps([{"name": "Panel", "stage": "interviewed", "on_fail": "cold_pool"}])
    assert "on_fail" not in out["steps"][0]
    assert any("cold_pool" in e for e in out["errors"])


def test_a_pass_may_skip_forward_but_never_loop_backwards():
    out = normalize_steps([
        {"name": "Screen", "stage": "screened", "on_pass": "offer"},
        {"name": "Panel", "stage": "interviewed"},
        {"name": "Offer", "stage": "offer"},
    ])
    assert out["steps"][0]["on_pass"] == "offer"

    looping = normalize_steps([
        {"name": "Screen", "stage": "screened"},
        {"name": "Panel", "stage": "interviewed", "on_pass": "screen"},
    ])
    assert "on_pass" not in looping["steps"][1]
    assert any("loop" in e for e in looping["errors"])


def test_round_mechanics_that_change_what_happens_are_kept():
    out = normalize_steps([
        {"name": "Panel", "stage": "interviewed",
         "interview": {"required_reviewers": 3, "calendar_required": True}},
        {"name": "Take-home", "stage": "interviewed",
         "interview": {"required_reviewers": 0, "calendar_required": False}},
    ])
    panel, take_home = out["steps"]
    assert panel["interview"]["required_reviewers"] == 3
    assert panel["interview"]["calendar_required"] is True
    # Zero write-ups is not a rule, it is an unanswered field - and a take-home has no slot.
    assert "required_reviewers" not in take_home["interview"]
    assert take_home["interview"]["calendar_required"] is False


@pytest.mark.parametrize("stage", CONFIGURABLE_STAGES)
def test_every_offered_stage_is_actually_accepted(stage):
    """The options a UI shows and the ones the service takes cannot drift apart."""
    assert normalize_steps([{"name": "Step", "stage": stage}])["steps"]


# ── The guard, once a process exists ─────────────────────────────────────────

def test_stage_the_process_never_uses_is_not_a_skipped_stage():
    # Application review → offer. No interview exists at this company, so refusing the
    # offer because "interviewed never happened" would be refusing their actual process.
    stages = stages_in_use(normalize_steps(
        _steps(("Application review", "screened"), ("Offer", "offer")))["steps"])
    assert stage_refusal("screened", "offer", stages=stages) is None


def test_a_stage_the_process_does_use_is_still_enforced():
    stages = stages_in_use(normalize_steps(
        _steps(("Screen", "screened"), ("Panel", "interviewed"), ("Offer", "offer")))["steps"])
    why = stage_refusal("screened", "offer", stages=stages)
    assert why and "interviewed" in why


def test_without_a_process_the_full_spine_still_applies():
    why = stage_refusal("sourced", "offer")
    assert why and "screened" in why and "interviewed" in why


def test_hired_is_always_reachable_from_the_last_step():
    stages = stages_in_use(normalize_steps(_steps(("Live test", "interviewed")))["steps"])
    assert stage_refusal("interviewed", "hired", stages=stages) is None


# ── Which hires need a process at all ────────────────────────────────────────

def test_native_agent_needs_no_process():
    assert HiringProcessService.missing_process({"hire_type": "agent"}) is False


def test_human_hire_without_steps_is_missing_one():
    assert HiringProcessService.missing_process({"hire_type": "human", "role_spec": {}}) is True


def test_human_hire_with_steps_is_not():
    req = {"hire_type": "human",
           "role_spec": {"hiring_process": {"steps": _steps(("Screen", "screened"))}}}
    assert HiringProcessService.missing_process(req) is False


# ── Walking a candidate through the steps ────────────────────────────────────

def _req_with(*pairs):
    return {"id": "req1", "hire_type": "human",
            "role_spec": {"hiring_process": {
                "name": "Ours", "steps": normalize_steps(_steps(*pairs))["steps"]}}}


def test_current_step_is_derived_from_stage_when_none_was_recorded():
    req = _req_with(("Screen", "screened"), ("Panel", "interviewed"), ("Offer", "offer"))
    cand = {"id": "c1", "stage": "screened"}
    assert HiringProcessService.current_step(cand, req)["name"] == "Screen"


def test_recorded_step_wins_over_the_stage():
    req = _req_with(("Take-home", "interviewed"), ("Panel", "interviewed"))
    cand = {"id": "c1", "stage": "interviewed", "process_step_key": "panel"}
    assert HiringProcessService.current_step(cand, req)["name"] == "Panel"


def test_next_step_knows_when_the_process_is_finished():
    req = _req_with(("Screen", "screened"), ("Offer", "offer"))
    cand = {"id": "c1", "stage": "offer", "process_step_key": "offer"}
    assert HiringProcessService.next_step(cand, req) is None


def test_progress_reads_as_a_position_not_a_stage():
    req = _req_with(("Screen", "screened"), ("Take-home", "interviewed"), ("Panel", "interviewed"))
    cand = {"id": "c1", "stage": "interviewed", "process_step_key": "take_home"}
    p = HiringProcessService.progress(cand, req)
    assert p["step"] == "Take-home"
    assert (p["step_number"], p["total_steps"]) == (2, 3)
    assert p["next"] == "Panel"


def test_no_process_means_no_position_rather_than_a_wrong_one():
    assert HiringProcessService.progress({"stage": "screened"},
                                         {"hire_type": "human"}) == {"configured": False}


# ── What the owner sees at the hire gate ─────────────────────────────────────

def test_required_steps_never_recorded_are_named_at_the_offer():
    req = _req_with(("Screen", "screened"), ("Reference check", "interviewed"))
    cand = {"id": "c1", "stage": "offer",
            "scorecard": {"process_steps": {"screen": {"outcome": "passed"}}}}
    assert HiringProcessService.skipped_required_steps(cand, req) == ["Reference check"]


def test_steps_still_ahead_of_the_candidate_are_not_called_skipped():
    req = _req_with(("Screen", "screened"), ("Panel", "interviewed"))
    cand = {"id": "c1", "stage": "screened", "scorecard": {}}
    assert HiringProcessService.skipped_required_steps(cand, req) == []


def test_optional_steps_are_not_called_skipped():
    steps = normalize_steps([{"name": "Culture chat", "stage": "screened", "required": False}])
    req = {"id": "r", "hire_type": "human", "role_spec": {"hiring_process": {"steps": steps["steps"]}}}
    assert HiringProcessService.skipped_required_steps({"stage": "offer", "scorecard": {}}, req) == []


# ── The hooks actually firing ────────────────────────────────────────────────

def _service_with(cand: dict, req: dict):
    """A process service over two in-memory repositories."""
    from app.services.hiring.process import HiringProcessService

    store = dict(cand)

    class Cands:
        def get_by_id(self, cid):
            return dict(store) if cid == store["id"] else None

        def patch(self, cid, data):
            store.update(data)
            return dict(store)

    class Reqs:
        def get_by_id(self, rid):
            return dict(req)

        def set_status(self, rid, status):
            return None

    svc = HiringProcessService(cands=Cands(), reqs=Reqs())
    return svc, store


def test_entering_a_step_runs_its_on_enter_work(monkeypatch):
    made = []
    monkeypatch.setattr("app.services.workflow.task_service.TaskService.create_task",
                        lambda self, company_id, data: made.append(data) or {"id": "t1"})

    req = {"id": "req1", "company_id": "co1", "hire_type": "human", "title": "QA",
           "role_spec": {"hiring_process": {"steps": normalize_steps([
               {"name": "Screen", "stage": "screened"},
               {"name": "Panel", "stage": "interviewed", "on_enter": ["notify_owner"],
                "owner": {"type": "human", "owner_role": "Engineering Manager"}},
           ])["steps"]}}}
    svc, store = _service_with(
        {"id": "c1", "company_id": "co1", "requisition_id": "req1", "kind": "human",
         "name": "A Person", "stage": "screened", "process_step_key": "screen",
         "scorecard": {}}, req)

    out = svc.complete_step("c1", step_key="screen", outcome="passed")

    assert out["next"]["name"] == "Panel"
    assert store["process_step_key"] == "panel"
    assert len(made) == 1 and "Panel" in made[0]["title"]
    assert "Engineering Manager" in made[0]["description"]
    assert [r["action"] for r in store["scorecard"]["automation"]] == ["notify_owner"]


def test_a_message_to_the_candidate_waits_for_a_person(monkeypatch):
    """The step asked for it; a human still decides. Nothing is sent by the hook itself."""
    sent, approvals = [], []
    monkeypatch.setattr("app.services.hiring.candidate_notice_service.CandidateNoticeService.notify",
                        lambda self, c, stage, **k: sent.append(stage) or {"sent": True})
    monkeypatch.setattr("app.services.workflow.approval_service.ApprovalService.request_approval",
                        lambda self, **kw: approvals.append(kw) or {"id": "ap1"})

    req = {"id": "req1", "company_id": "co1", "hire_type": "human", "title": "QA",
           "hr_department_id": "hr1",
           "role_spec": {"hiring_process": {"steps": normalize_steps([
               {"name": "Screen", "stage": "screened"},
               {"name": "Panel", "stage": "interviewed", "on_enter": ["notify_candidate"]},
           ])["steps"]}}}
    svc, store = _service_with(
        {"id": "c1", "company_id": "co1", "requisition_id": "req1", "kind": "human",
         "name": "A Person", "stage": "screened", "process_step_key": "screen",
         "scorecard": {}}, req)

    svc.complete_step("c1", step_key="screen", outcome="passed")

    assert sent == []                                  # not sent by the hook
    assert approvals and approvals[0]["type"] == "hiring_step_action"
    logged = store["scorecard"]["automation"][-1]
    assert logged["awaiting_approval"] is True and logged["approval_id"] == "ap1"


def test_a_failing_hook_never_stops_the_pipeline(monkeypatch):
    def boom(self, company_id, data):
        raise RuntimeError("task service down")

    monkeypatch.setattr("app.services.workflow.task_service.TaskService.create_task", boom)

    req = {"id": "req1", "company_id": "co1", "hire_type": "human", "title": "QA",
           "role_spec": {"hiring_process": {"steps": normalize_steps([
               {"name": "Screen", "stage": "screened"},
               {"name": "Panel", "stage": "interviewed", "on_enter": ["notify_owner"]},
           ])["steps"]}}}
    svc, store = _service_with(
        {"id": "c1", "company_id": "co1", "requisition_id": "req1", "kind": "human",
         "name": "A Person", "stage": "screened", "process_step_key": "screen",
         "scorecard": {}}, req)

    out = svc.complete_step("c1", step_key="screen", outcome="passed")

    assert out["next"]["name"] == "Panel"              # the move still happened
    assert store["stage"] == "interviewed"
    assert store["scorecard"]["automation"][-1]["ran"] is False


# ── Hold, and the write-ups a round owes ─────────────────────────────────────
# Both are the same failure in different clothes: a decision that leaves no trace. A held
# candidate looks like one nobody got round to; a round passed on one person's notes looks
# like a panel decision.

def _panel_req(required_reviewers=0):
    steps = normalize_steps([
        {"name": "Screen", "stage": "screened"},
        {"name": "Tech round 1", "stage": "interviewed",
         "interview": {"required_reviewers": required_reviewers} if required_reviewers else {}},
        {"name": "Offer", "stage": "offer"},
    ])["steps"]
    return {"id": "req1", "company_id": "co1", "hire_type": "human",
            "role_spec": {"hiring_process": {"name": "Ours", "steps": steps}}}


def _at_step(step_key, **over):
    return {"id": "c1", "company_id": "co1", "requisition_id": "req1", "kind": "human",
            "name": "A Person", "stage": "interviewed", "process_step_key": step_key,
            "scorecard": {}, **over}


def test_hold_keeps_the_candidate_exactly_where_they_are():
    req = _panel_req()
    svc, store = _service_with(_at_step("tech_round_1"), req)

    out = svc.complete_step("c1", step_key="tech_round_1", outcome="hold",
                            notes="waiting on the budget")

    assert out["held"] is True
    assert "next" not in out
    assert store["process_step_key"] == "tech_round_1"      # nobody moved
    assert store["stage"] == "interviewed"
    assert store["scorecard"]["process_steps"]["tech_round_1"]["outcome"] == "hold"


def test_a_hold_is_visible_rather_than_silent():
    """The whole failure mode of hold is that it looks like nothing happened."""
    req = _panel_req()
    cand = _at_step("tech_round_1",
                    scorecard={"process_steps": {"tech_round_1": {"outcome": "hold"}}})
    assert HiringProcessService.is_held(cand) is True
    assert HiringProcessService.progress(cand, req)["on_hold"] is True


def test_a_candidate_moving_normally_is_not_shown_as_held():
    req = _panel_req()
    cand = _at_step("tech_round_1",
                    scorecard={"process_steps": {"screen": {"outcome": "passed"}}})
    assert HiringProcessService.is_held(cand) is False
    assert HiringProcessService.progress(cand, req)["on_hold"] is False


def test_a_round_owing_write_ups_does_not_pass_on_one_persons_notes(monkeypatch):
    monkeypatch.setattr(
        "app.services.hiring.interview_service.InterviewService.count_feedback",
        lambda self, company_id, candidate_id, round_name=None: 1)
    req = _panel_req(required_reviewers=3)
    svc, store = _service_with(_at_step("tech_round_1"), req)

    out = svc.complete_step("c1", step_key="tech_round_1", outcome="passed")

    assert out["code"] == "WRITE_UPS_MISSING"
    assert out["outstanding"] == 2
    assert store["process_step_key"] == "tech_round_1"      # refused, so nobody moved


def test_the_last_write_up_releases_the_round(monkeypatch):
    monkeypatch.setattr(
        "app.services.hiring.interview_service.InterviewService.count_feedback",
        lambda self, company_id, candidate_id, round_name=None: 3)
    req = _panel_req(required_reviewers=3)
    svc, store = _service_with(_at_step("tech_round_1"), req)

    out = svc.complete_step("c1", step_key="tech_round_1", outcome="passed")

    assert out["next"]["name"] == "Offer"
    assert store["process_step_key"] == "offer"


def test_the_company_can_proceed_without_them_deliberately(monkeypatch):
    """A gate, not a wall - and the override is recorded rather than silent."""
    monkeypatch.setattr(
        "app.services.hiring.interview_service.InterviewService.count_feedback",
        lambda self, company_id, candidate_id, round_name=None: 0)
    req = _panel_req(required_reviewers=2)
    svc, _ = _service_with(_at_step("tech_round_1"), req)

    out = svc.complete_step("c1", step_key="tech_round_1", outcome="passed", force=True)
    assert out["next"]["name"] == "Offer"


def test_a_rejection_is_never_held_up_by_missing_write_ups(monkeypatch):
    """Nobody should have to file three assessments before a no can be recorded."""
    monkeypatch.setattr(
        "app.services.hiring.interview_service.InterviewService.count_feedback",
        lambda self, company_id, candidate_id, round_name=None: 0)
    req = _panel_req(required_reviewers=3)
    svc, store = _service_with(_at_step("tech_round_1"), req)

    out = svc.complete_step("c1", step_key="tech_round_1", outcome="failed",
                            notes="not at this level")
    assert out["stopped"] is True
    assert store["stage"] == "rejected"


def test_a_round_that_asks_for_no_write_ups_is_not_gated():
    req = _panel_req()
    svc, store = _service_with(_at_step("tech_round_1"), req)
    out = svc.complete_step("c1", step_key="tech_round_1", outcome="passed")
    assert out["next"]["name"] == "Offer"


# ── An owner has to be somebody who exists ───────────────────────────────────

def test_a_step_cannot_be_assigned_to_an_agent_this_workspace_does_not_have(monkeypatch):
    """Otherwise the step has an owner on paper and nobody in practice - the same failure
    as no owner, except it looks answered."""
    monkeypatch.setattr(
        "app.repositories.agent_repository.AgentRepository.get_all_by_company",
        lambda self, company_id: [{"role": "hr_director", "name": "Harper"}])

    steps = normalize_steps([
        {"name": "Screen", "stage": "screened",
         "owner": {"type": "agent", "agent_role": "hr_director"}},
        {"name": "Panel", "stage": "interviewed",
         "owner": {"type": "agent", "agent_role": "ghost_recruiter"}},
    ])["steps"]
    errors = []
    HiringProcessService().verify_owner_agents("co1", steps, errors)

    assert steps[0]["owner"]["agent_role"] == "hr_director"     # real one survives
    assert "agent_role" not in steps[1]["owner"]                # the ghost is cleared
    assert steps[1]["name"] == "Panel"                          # the step itself is kept
    assert any("ghost_recruiter" in e for e in errors)


def test_a_lookup_that_fails_does_not_strip_real_assignments(monkeypatch):
    def boom(self, company_id):
        raise RuntimeError("agents unavailable")

    monkeypatch.setattr(
        "app.repositories.agent_repository.AgentRepository.get_all_by_company", boom)

    steps = normalize_steps([{"name": "Screen", "stage": "screened",
                              "owner": {"type": "agent", "agent_role": "hr_director"}}])["steps"]
    errors = []
    HiringProcessService().verify_owner_agents("co1", steps, errors)

    assert steps[0]["owner"]["agent_role"] == "hr_director"
    assert errors == []
