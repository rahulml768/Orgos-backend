"""Feature A — every workflow must have at least one approval step."""

from app.workflows.validator import validate_workflow_seed
from app.workflows.seeds.marketing_workflows import (
    MARKETING_WORKFLOW_SEEDS, _wf, _agent, _approval, _inp,
)


def test_seed_without_approval_is_rejected():
    seed = _wf(
        "no_gate", "No Gate", "Test",
        [_inp("goal", "Goal")],
        [_agent("copy", "content_writer", "Write copy for {{goal}}.")],
    )
    cleaned, errors = validate_workflow_seed(seed)
    assert cleaned is None
    assert any("approval" in e for e in errors)


def test_seed_with_approval_is_accepted():
    seed = _wf(
        "has_gate", "Has Gate", "Test",
        [_inp("goal", "Goal")],
        [
            _agent("copy", "content_writer", "Write copy for {{goal}}."),
            _approval("approve", "Approve", depends=["copy"]),
        ],
    )
    cleaned, errors = validate_workflow_seed(seed)
    assert not errors
    assert cleaned is not None


def test_all_marketing_seeds_have_an_approval_gate():
    for seed in MARKETING_WORKFLOW_SEEDS:
        cleaned, errors = validate_workflow_seed(seed)
        assert cleaned is not None, f"{seed['slug']} failed validation: {errors}"
        assert any(s["kind"] == "approval" for s in cleaned["steps"]), (
            f"{seed['slug']} has no approval gate"
        )
