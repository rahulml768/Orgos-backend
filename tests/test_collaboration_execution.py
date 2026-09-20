"""Deep execution tests for discussion + review steps.

The agent layer (LLM + DB) is faked via `_invoke_agent` so we exercise the REAL
orchestration logic: parallel proposals, lead synthesis, the critique/revise loop,
early-stop on APPROVED, round exhaustion, prior-context passing, and state capture.
"""

import types
import pytest

from app.workflows.engine import WorkflowEngine
from app.workflows.phases import build_phases_for_run


class _StubAgents:
    """Minimal AgentRepository stand-in: discussion/review steps resolve a lead
    or reviewer node for its persona/name; the actual run goes through the faked
    `_invoke_agent`, so a name-only node is enough."""
    def find_in_department(self, department_id, role_or_name):
        return {"name": (role_or_name or "agent").replace("_", " ").title(), "role": role_or_name}


def make_engine(responder):
    """An engine whose `_invoke_agent` is scripted by `responder(role, task) -> output`."""
    eng = WorkflowEngine.__new__(WorkflowEngine)
    eng._agents = _StubAgents()
    calls: list[dict] = []

    def fake_invoke(self, company_id, department_id, role, task, context, director_reply_fn=None, job=None):
        calls.append({"role": role, "task": task, "context": context, "job": job})
        node = {"name": role.replace("_", " ").title()}
        return node, responder(role, task)

    eng._invoke_agent = types.MethodType(fake_invoke, eng)
    eng._calls = calls
    return eng


# ── Discussion (roundtable) ───────────────────────────────────────────────────

def test_discussion_full_flow():
    def responder(role, task):
        if "TEAM DISCUSSION" in task:
            return f"{role}'s proposal: do X"
        if "leading this discussion" in task:
            return "Final: combined approach Y"
        return "?"

    eng = make_engine(responder)
    step = {
        "id": "d1", "kind": "discussion",
        "question": "Best angle for {{goal}}?",
        "participants": ["campaign_manager", "content_writer", "brand_voice_specialist"],
        "lead": "campaign_manager",
    }
    state = {"steps": {}}
    out = eng._run_discussion_step("co", "dep", step, {"goal": "Diwali"}, state)

    # 3 parallel proposals + 1 lead synthesis
    assert len(eng._calls) == 4
    assert eng._calls[0]["job"] is not None
    assert all(c["job"] is eng._calls[0]["job"] for c in eng._calls)
    propose = [c for c in eng._calls if "TEAM DISCUSSION" in c["task"]]
    assert {c["role"] for c in propose} == {
        "campaign_manager", "content_writer", "brand_voice_specialist",
    }
    synth = [c for c in eng._calls if "leading this discussion" in c["task"]][0]
    assert synth["role"] == "campaign_manager"  # lead decides
    for r in ("campaign_manager", "content_writer", "brand_voice_specialist"):
        assert f"{r}'s proposal" in synth["task"]  # all proposals fed to the lead

    assert out["output"].startswith("AGREED APPROACH")
    assert "combined approach Y" in out["output"]
    assert out["role"] == "campaign_manager"

    d = state["discussions"]["d1"]
    assert len(d["proposals"]) == 3
    assert d["decision"] == "Final: combined approach Y"
    assert "Diwali" in d["question"]  # {{goal}} rendered


def test_discussion_passes_prior_context():
    seen = {}

    def responder(role, task):
        return "ok"

    eng = make_engine(responder)
    # capture context handed to participants
    orig = eng._invoke_agent

    def capture(self, company_id, department_id, role, task, context, director_reply_fn=None, job=None):
        seen.setdefault(role, context)
        return orig(company_id, department_id, role, task, context, director_reply_fn=director_reply_fn, job=job)

    eng._invoke_agent = types.MethodType(capture, eng)

    state = {"steps": {"research": {"status": "done", "output": "Gen-Z prefers D2C"}}}
    step = {
        "id": "d1", "kind": "discussion", "question": "q",
        "participants": ["campaign_manager", "content_writer"], "lead": "campaign_manager",
    }
    eng._run_discussion_step("co", "dep", step, {}, state)
    assert any("Gen-Z prefers D2C" in (ctx or "") for ctx in seen.values())


def test_discussion_requires_two_participants():
    eng = make_engine(lambda r, t: "x")
    step = {
        "id": "d", "kind": "discussion", "question": "q",
        "participants": ["campaign_manager"], "lead": "campaign_manager",
    }
    with pytest.raises(RuntimeError):
        eng._run_discussion_step("co", "dep", step, {}, {"steps": {}})


# ── Review (critique loop) ────────────────────────────────────────────────────

def test_review_approved_first_round_no_revision():
    def responder(role, task):
        if role == "brand_voice_specialist":
            return "APPROVED"
        return "draft copy v1"

    eng = make_engine(responder)
    step = {
        "id": "r1", "kind": "review", "role": "content_writer",
        "reviewer": "brand_voice_specialist", "task": "Write copy", "rounds": 2,
    }
    state = {"steps": {}}
    out = eng._run_review_step("co", "dep", step, {}, state)

    # worker once + reviewer once, NO revise call despite rounds=2
    assert [c["role"] for c in eng._calls] == ["content_writer", "brand_voice_specialist"]
    assert out["output"] == "draft copy v1"
    assert state["reviews"]["r1"]["rounds"] == 1
    assert state["reviews"]["r1"]["reviewer"] == "brand_voice_specialist"


def test_review_revise_then_approve():
    rev_n = {"n": 0}

    def responder(role, task):
        if role == "brand_voice_specialist":
            rev_n["n"] += 1
            return "Fix the hook, add CTA" if rev_n["n"] == 1 else "APPROVED"
        if "Revise" in task:
            return "draft copy v2 (revised)"
        return "draft copy v1"

    eng = make_engine(responder)
    step = {
        "id": "r1", "kind": "review", "role": "content_writer",
        "reviewer": "brand_voice_specialist", "task": "Write copy", "rounds": 2,
    }
    state = {"steps": {}}
    out = eng._run_review_step("co", "dep", step, {}, state)

    assert [c["role"] for c in eng._calls] == [
        "content_writer", "brand_voice_specialist",   # initial + critique
        "content_writer", "brand_voice_specialist",   # revise + approve
    ]
    assert out["output"] == "draft copy v2 (revised)"
    assert state["reviews"]["r1"]["rounds"] == 2
    assert state["reviews"]["r1"]["critiques"] == ["Fix the hook, add CTA", "APPROVED"]


def test_review_never_approved_exhausts_rounds():
    def responder(role, task):
        if role == "brand_voice_specialist":
            return "Still needs work"
        if "Revise" in task:
            return "revised again"
        return "draft v1"

    eng = make_engine(responder)
    step = {
        "id": "r1", "kind": "review", "role": "content_writer",
        "reviewer": "brand_voice_specialist", "task": "Write copy", "rounds": 2,
    }
    state = {"steps": {}}
    out = eng._run_review_step("co", "dep", step, {}, state)

    roles = [c["role"] for c in eng._calls]
    assert roles.count("brand_voice_specialist") == 2     # 2 critique rounds
    assert roles.count("content_writer") == 3             # initial + 2 revisions
    assert state["reviews"]["r1"]["rounds"] == 2
    assert out["output"] == "revised again"               # final revision is the deliverable


def test_review_clamps_rounds_at_runtime():
    """Even if a malformed step slips rounds=9 past the validator, the loop is bounded."""
    def responder(role, task):
        return "Still needs work" if role == "brand_voice_specialist" else "v"

    eng = make_engine(responder)
    step = {
        "id": "r1", "kind": "review", "role": "content_writer",
        "reviewer": "brand_voice_specialist", "task": "t", "rounds": 9,
    }
    state = {"steps": {}}
    eng._run_review_step("co", "dep", step, {}, state)
    assert state["reviews"]["r1"]["rounds"] == 2  # clamped to max 2


# ── Dispatch + live phase rendering ───────────────────────────────────────────

def test_run_step_dispatches_both_kinds():
    eng = make_engine(lambda role, task: "APPROVED" if role == "brand_voice_specialist" else "x")
    state = {"steps": {}}

    dstep = {
        "id": "d", "kind": "discussion", "question": "q",
        "participants": ["campaign_manager", "content_writer"], "lead": "campaign_manager",
    }
    out_d = eng._run_step("co", "dep", "run1", dstep, {}, state, {})
    assert out_d["output"].startswith("AGREED APPROACH")
    assert "discussions" in state

    rstep = {
        "id": "r", "kind": "review", "role": "content_writer",
        "reviewer": "brand_voice_specialist", "task": "t", "rounds": 1,
    }
    eng._run_step("co", "dep", "run1", rstep, {}, state, {})
    assert "reviews" in state


def test_phases_render_collaboration_run():
    steps = [
        {"id": "d", "kind": "discussion", "question": "q",
         "participants": ["campaign_manager", "content_writer"], "lead": "campaign_manager",
         "phase": "strategy"},
        {"id": "r", "kind": "review", "role": "content_writer",
         "reviewer": "brand_voice_specialist", "task": "t", "phase": "create"},
    ]
    steps_state = {
        "d": {"status": "done", "role": "campaign_manager", "summary": "agreed approach"},
        "r": {"status": "running", "role": "content_writer"},
    }
    phases = build_phases_for_run(
        steps, steps_state=steps_state, current_step_index=1, current_step_id="r",
        run_status="running", pending_step_id=None,
        role_names={"campaign_manager": "Casey", "content_writer": "Blake",
                    "brand_voice_specialist": "Maya"},
    )
    flat = [s for ph in phases for s in ph["steps"]]
    kinds = {s["kind"] for s in flat}
    assert "discussion" in kinds and "review" in kinds

    disc = next(s for s in flat if s["kind"] == "discussion")
    assert "Casey" in disc["participants"] and disc["status"] == "done"
    rev = next(s for s in flat if s["kind"] == "review")
    assert rev["reviewer"] == "Maya" and rev["status"] == "running"


def test_collaboration_transcript_surfaced_to_ui():
    """The full transcript (proposals, decision, critiques) must reach the run payload."""
    steps = [
        {"id": "d", "kind": "discussion", "question": "Best angle?",
         "participants": ["campaign_manager", "content_writer"], "lead": "campaign_manager",
         "phase": "strategy"},
        {"id": "r", "kind": "review", "role": "content_writer",
         "reviewer": "brand_voice_specialist", "task": "Polish", "phase": "create"},
    ]
    steps_state = {
        "d": {"status": "done", "role": "campaign_manager", "summary": "agreed"},
        "r": {"status": "done", "role": "content_writer", "agent": "Blake",
              "output": "final copy"},
    }
    discussions = {"d": {
        "question": "Best angle?",
        "proposals": {"Casey": "angle A", "Blake": "angle B"},
        "lead": "Casey", "decision": "go with A+B blend",
    }}
    reviews = {"r": {"worker": "Blake", "reviewer": "Maya", "rounds": 2,
                     "critiques": ["fix hook", "APPROVED"]}}

    phases = build_phases_for_run(
        steps, steps_state=steps_state, current_step_index=2, current_step_id=None,
        run_status="completed", pending_step_id=None,
        role_names={"campaign_manager": "Casey", "content_writer": "Blake",
                    "brand_voice_specialist": "Maya"},
        discussions=discussions, reviews=reviews,
    )
    flat = [s for ph in phases for s in ph["steps"]]

    disc = next(s for s in flat if s["kind"] == "discussion")["collaboration"]
    assert disc["decided_by"] == "Casey"
    assert disc["decision"] == "go with A+B blend"
    assert {p["agent"] for p in disc["proposals"]} == {"Casey", "Blake"}

    rev = next(s for s in flat if s["kind"] == "review")["collaboration"]
    assert rev["reviewer"] == "Maya"
    assert rev["rounds"] == 2
    assert [c["round"] for c in rev["critiques"]] == [1, 2]
    assert rev["final_output"] == "final copy"


def test_collaboration_none_before_step_runs():
    """Discussion/review steps not yet run expose collaboration=None (UI shows nothing)."""
    steps = [{"id": "d", "kind": "discussion", "question": "q",
              "participants": ["campaign_manager", "content_writer"], "lead": "campaign_manager"}]
    phases = build_phases_for_run(
        steps, steps_state={}, current_step_index=0, current_step_id="d",
        run_status="running", pending_step_id=None, role_names={},
    )
    disc = next(s for ph in phases for s in ph["steps"] if s["kind"] == "discussion")
    assert disc["collaboration"] is None
