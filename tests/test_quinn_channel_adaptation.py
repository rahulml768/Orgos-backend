"""Exercise Quinn's batch flow; LLM, storage, and image generation stay mocked."""

import pytest

from app.agents.marketing.social_media_manager import SocialMediaManager


def agent_for_batch(responses, task="Write LinkedIn and Twitter posts, text-only"):
    agent = SocialMediaManager.__new__(SocialMediaManager)
    agent._task = task
    agent._recent_openings = lambda: []
    agent.post_targets = lambda *a: {}
    agent.account_post_limits = lambda: {"linkedin": 3000, "twitter": 280, "instagram": 2200}
    agent.social_shape_brief = lambda **kw: agent.social_channel_brief()
    prompts = []
    queue = iter(responses)
    def llm(prompt, **kwargs):
        prompts.append(prompt)
        return next(queue)
    agent._llm_json_ctx = llm
    agent.ground_social_urls = lambda posts, *a: posts
    agent.grow_thin = lambda posts, *a: posts
    agent.humanize_social = lambda posts: posts
    agent.dedupe_within_platform = lambda posts: posts
    agent.edit_social_set = lambda posts, *a: posts
    agent.ensure_publish_language = lambda posts, *a: posts
    agent.enforce_post_limits = lambda *a: []
    agent.drop_invented_specifics = lambda posts: []
    agent.strip_unsourced = lambda posts: []
    agent.provider_connected = lambda p: True
    saved = []
    agent._store_drafts = lambda topic, posts: saved.extend(posts)
    agent._publish_table = lambda *a: None
    agent._auto_save = lambda *a: None
    return agent, saved, prompts


def test_all_wrong_channels_are_dropped_and_required_channels_recovered():
    agent, saved, prompts = agent_for_batch([
        {"posts": [{"platform": "instagram", "copy": "Nobody requested this caption"}]},
        {"posts": [
            {"platform": "LinkedIn", "copy": "Review the decision before handing work to your team."},
            {"platform": "X", "copy": "A handoff is useful when the next person knows the next step."},
        ]},
    ])
    result, _ = agent._adapt_posts_for_platforms({"source_topic": "Handoffs",
                                                "platforms": ["linkedin", "twitter"]})
    assert result["success"]
    assert {p["platform"].lower() for p in saved} == {"linkedin", "twitter"}
    assert len(prompts) == 2


def test_model_requesting_only_wrong_channel_still_honours_founder():
    agent, saved, _ = agent_for_batch([
        {"posts": [{"platform": "linkedin", "copy": "A useful professional handoff checklist."}]},
    ], task="Write a LinkedIn post, text-only")
    result, _ = agent._adapt_posts_for_platforms({"source_topic": "Handoffs",
                                                "platforms": ["instagram"]})
    assert result["success"]
    assert len(saved) == 1 and saved[0]["platform"] == "linkedin"


def test_missing_channel_is_not_reported_as_a_complete_batch():
    agent, saved, _ = agent_for_batch([
        {"posts": [{"platform": "linkedin", "copy": "A useful professional handoff checklist."}]},
        {"posts": []},
    ])
    result, _ = agent._adapt_posts_for_platforms({"source_topic": "Handoffs",
                                                "platforms": ["linkedin", "twitter"]})
    assert "incomplete" in result["error"]
    assert saved == []


def test_identical_copy_after_failed_rewrite_is_not_saved():
    copy = "A clear handoff gives the next person a decision they can act on."
    agent, saved, prompts = agent_for_batch([
        {"posts": [{"platform": p, "copy": copy} for p in ["linkedin", "twitter"]]},
        {"posts": []},
    ])
    result, _ = agent._adapt_posts_for_platforms({"source_topic": "Handoffs",
                                                "platforms": ["linkedin", "twitter"]})
    assert "repeats" in result["error"]
    assert len(prompts) == 2
    assert saved == []


@pytest.mark.parametrize("platforms", [42, {"linkedin": True}, [None], ["unsupported"]])
def test_malformed_platform_args_fail_without_generation(platforms):
    agent, saved, prompts = agent_for_batch([])
    result, _ = agent._adapt_posts_for_platforms({"source_topic": "Handoffs", "platforms": platforms})
    assert result.get("error")
    assert not saved and not prompts
