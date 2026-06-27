from app.workflows.validator import validate_workflow_seed, normalize_role
from app.workflows.seeds.marketing_workflows import _wf, _agent, _approval, _inp


def test_normalize_role_aliases():
    assert normalize_role("social_manager") == "social_media_manager"


def test_validate_social_post_seed():
    seed = _wf(
        "social_post_with_media",
        "Social Post",
        "Test",
        [_inp("topic", "Topic")],
        [
            _agent("copy", "content_writer", "Write copy."),
            _agent("visuals", "creative_designer", "Make image.", depends=["copy"]),
            _approval("approve", "Approve", depends=["visuals"]),
        ],
    )
    cleaned, errors = validate_workflow_seed(seed)
    assert not errors
    assert cleaned is not None
    assert len(cleaned["steps"]) == 3
