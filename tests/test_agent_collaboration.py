"""Tests for agent collaboration step kinds: discussion (roundtable) + review (critique loop)."""

from app.workflows.validator import validate_workflow_seed
from app.workflows.phases import derive_phases, build_phases_for_plan
from app.workflows.seeds.marketing_workflows import (
    _wf, _agent, _approval, _discussion, _review, _inp, MARKETING_WORKFLOW_SEEDS,
)


def test_discussion_validates():
    seed = _wf(
        "gen-test-disc", "Disc", "d", [_inp("goal", "Goal")],
        [
            _discussion(
                "angle", "Best angle for {{goal}}?",
                ["campaign_manager", "content_writer"], "campaign_manager",
            ),
            _agent("plan", "campaign_manager", "Plan using {{angle.output}}", depends=["angle"]),
            _approval("ok", "Approve", depends=["plan"]),
        ],
    )
    cleaned, errors = validate_workflow_seed(seed)
    assert not errors, errors
    disc = cleaned["steps"][0]
    assert disc["kind"] == "discussion"
    assert disc["participants"] == ["campaign_manager", "content_writer"]
    assert disc["lead"] == "campaign_manager"


def test_discussion_needs_two_participants():
    seed = _wf(
        "gen-bad-disc", "Bad", "d", [],
        [_discussion("angle", "Q?", ["campaign_manager"], "campaign_manager")],
    )
    cleaned, errors = validate_workflow_seed(seed)
    assert cleaned is None
    assert any("participants" in e for e in errors)


def test_review_validates_and_clamps_rounds():
    seed = _wf(
        "gen-test-rev", "Rev", "d", [],
        [
            _review("rc", "content_writer", "brand_voice_specialist", "Polish copy", rounds=5),
            _approval("ok", "Approve", depends=["rc"]),
        ],
    )
    cleaned, errors = validate_workflow_seed(seed)
    assert not errors, errors
    rev = cleaned["steps"][0]
    assert rev["kind"] == "review"
    assert rev["reviewer"] == "brand_voice_specialist"
    assert rev["rounds"] == 2  # clamped from 5


def test_review_rejects_unknown_reviewer():
    seed = _wf(
        "gen-bad-rev", "Bad", "d", [],
        [_review("rc", "content_writer", "not_a_role", "task")],
    )
    cleaned, errors = validate_workflow_seed(seed)
    assert cleaned is None
    assert any("reviewer" in e for e in errors)


def test_collaboration_phases_render():
    seed = _wf(
        "gen-phases", "P", "d", [],
        [
            _discussion("angle", "Q?", ["campaign_manager", "content_writer"], "campaign_manager"),
            _review("rc", "content_writer", "brand_voice_specialist", "Polish", depends=["angle"]),
            _approval("ok", "Approve", depends=["rc"]),
        ],
    )
    phases = derive_phases(seed["steps"])
    # discussion -> strategy (campaign_manager), review -> create (content_writer), approval -> review
    ids = [p["id"] for p in phases]
    assert "strategy" in ids
    assert "create" in ids
    assert any(p.get("kind") == "review" for p in phases)

    steps_ui = [
        {"id": "angle", "kind": "discussion", "title": "Team discussion"},
        {"id": "rc", "kind": "review", "agent_name": "Blake"},
        {"id": "ok", "kind": "approval", "title": "Approve"},
    ]
    plan_phases = build_phases_for_plan(seed["steps"], steps_ui, {})
    assert all(p["status"] == "pending" for p in plan_phases)


def test_flagship_template_has_collaboration():
    """campaign_launch_full should ship with a discussion + a review step, and still validate."""
    full = next(w for w in MARKETING_WORKFLOW_SEEDS if w["slug"] == "campaign_launch_full")
    kinds = [s.get("kind") for s in full["steps"]]
    assert "discussion" in kinds
    assert "review" in kinds
    cleaned, errors = validate_workflow_seed(full)
    assert not errors, errors
