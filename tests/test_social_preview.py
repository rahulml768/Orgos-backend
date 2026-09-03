"""Buffer/Later: the founder sees the post, not a spreadsheet of columns."""
from app.agents.marketing.social_preview import harvest_social_posts, posts_for_founder


def test_posts_for_founder_keeps_full_copy_and_hashtags():
    out = posts_for_founder([
        {"platform": "LinkedIn", "copy": "Founders hire AI employees.", "hashtags": "#AI"},
        {"platform": "Instagram", "copy": "Meet the team.", "hashtags": "#AI"},
    ])
    assert len(out) == 2
    assert out[0]["copy"].endswith("#AI")
    assert "Founders hire" in out[0]["copy"]


def test_harvest_finds_posts_even_on_a_connect_card():
    result = {
        "actions": [{
            "type": "connect_tool_suggestion",
            "provider": "instagram",
            "social_posts": [
                {"platform": "Instagram", "copy": "Launch day. The team is live."},
            ],
        }],
    }
    posts = harvest_social_posts(result)
    assert posts and posts[0]["copy"].startswith("Launch day")


def test_infer_adapt_instagram_does_not_need_pasted_copy():
    from app.agents.marketing.social_preview import infer_adapt_from_task
    topic, plats = infer_adapt_from_task("adapt our launch post for Instagram")
    assert "launch" in topic.lower()
    assert plats == ["Instagram"]


def test_empty_adapt_is_not_a_card():
    assert posts_for_founder([{"platform": "LinkedIn", "copy": ""}]) == []
    assert harvest_social_posts({"actions": []}) is None
