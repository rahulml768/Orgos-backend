"""Tests for workflow phase derivation and status."""

from app.workflows.phases import derive_phases, build_phases_for_plan, PHASE_REVIEW
from app.workflows.seeds.marketing_workflows import _wf, _agent, _approval, _parallel, _inp


def test_social_post_phases():
    seed = _wf(
        "social_post_with_media",
        "Social Post",
        "Test",
        [_inp("topic", "Topic")],
        [
            _agent("copy", "content_writer", "Write copy."),
            _agent("visuals", "creative_designer", "Make image.", depends=["copy"]),
            _agent("adapt", "social_media_manager", "Adapt.", depends=["visuals"]),
            _approval("approve_post", "Approve", depends=["adapt"]),
        ],
    )
    phases = derive_phases(seed["steps"])
    ids = [p["id"] for p in phases]
    assert PHASE_REVIEW in ids[-1] or ids[-1].startswith("review")
    assert any(p["id"] == "create" for p in phases)


def test_plan_card_phases_pending():
    seed = _wf(
        "test",
        "T",
        "D",
        [],
        [
            _agent("copy", "content_writer", "Write."),
            _approval("ok", "OK", depends=["copy"]),
        ],
    )
    steps_ui = [
        {"id": "copy", "kind": "agent", "agent_name": "Blake", "task_preview": "Write."},
        {"id": "ok", "kind": "approval", "title": "OK"},
    ]
    phases = build_phases_for_plan(seed["steps"], steps_ui, {"content_writer": "Blake"})
    assert len(phases) == 2
    assert phases[0]["status"] == "pending"
    assert len(phases[0]["steps"]) >= 1
