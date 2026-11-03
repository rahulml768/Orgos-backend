"""Jordan's image ids must reach Quinn even when she depends on Blake, not Jordan."""

import uuid

from app.agents.marketing.director import (
    add_missing_social_manager,
    handoff_assets,
)

_ASSET = str(uuid.uuid4())
_ASSET2 = str(uuid.uuid4())

TEAM = [
    {"role": "content_writer"},
    {"role": "creative_designer"},
    {"role": "social_media_manager"},
]


def test_handoff_from_single_prior_actions():
    prior = {
        "to": "creative_designer",
        "actions": [{"type": "image_generated", "asset_id": _ASSET}],
        "assets": [],
    }
    block = handoff_assets(prior)
    assert _ASSET in block
    assert "placeholder" in block.lower()


def test_handoff_collects_from_all_delegations_not_only_direct_prior():
    """Quinn depends_on content_writer but Jordan ran in parallel - ids live on Jordan."""
    delegations = [
        {
            "to": "creative_designer",
            "actions": [{"type": "image_generated", "asset_id": _ASSET}],
            "assets": [{"asset_id": _ASSET, "platform": "instagram"}],
        },
        {
            "to": "content_writer",
            "output": "Draft caption about Agentra",
            "actions": [],
            "assets": [],
        },
    ]
    block = handoff_assets(all_delegations=delegations)
    assert _ASSET in block
    assert "creative_designer" in block


def test_handoff_deduplicates_multiple_assets():
    delegations = [
        {
            "to": "creative_designer",
            "actions": [
                {"type": "image_generated", "asset_id": _ASSET},
                {"type": "image_generated", "asset_id": _ASSET2},
            ],
            "assets": [],
        },
    ]
    block = handoff_assets(all_delegations=delegations)
    assert _ASSET in block and _ASSET2 in block
    assert block.count(_ASSET) == 1


def test_handoff_ignores_fake_ids():
    prior = {
        "to": "creative_designer",
        "actions": [{"type": "image_generated", "asset_id": "<image_asset_id_placeholder>"}],
    }
    assert handoff_assets(prior) == ""


def test_platform_post_adds_quinn_when_missing():
    task = "Create an Instagram post about what Agentra does, including an image"
    plan = [
        {"role": "content_writer", "task": "draft copy", "depends_on": None},
        {"role": "creative_designer", "task": "make image", "depends_on": None},
    ]
    out = add_missing_social_manager(task, plan, TEAM)
    roles = [s["role"] for s in out]
    assert roles == ["content_writer", "creative_designer", "social_media_manager"]
    quinn = out[-1]
    assert quinn["depends_on"] == "content_writer"
    assert "schedule_social_post" in quinn["task"]


def test_quinn_not_added_when_already_planned():
    plan = [
        {"role": "content_writer", "task": "draft"},
        {"role": "social_media_manager", "task": "adapt"},
    ]
    assert len(add_missing_social_manager("linkedin post", plan, TEAM)) == 2


def test_quinn_not_added_for_non_post_work():
    assert add_missing_social_manager("write a blog post", [{"role": "content_writer"}], TEAM) \
        == [{"role": "content_writer"}]
