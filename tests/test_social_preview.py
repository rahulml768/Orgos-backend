"""Buffer/Later: the founder sees the post, not a spreadsheet of columns."""
from app.agents.language_pref import deliverable_language_block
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


def test_infer_adapt_keeps_x_and_linkedin():
    from app.agents.marketing.social_preview import infer_adapt_from_task
    _topic, plats = infer_adapt_from_task(
        "Adapt the launch post for X/Twitter and LinkedIn"
    )
    assert plats == ["Twitter", "LinkedIn"]


def test_infer_adapt_does_not_read_dimensions_as_x():
    from app.agents.marketing.social_preview import infer_adapt_from_task
    _topic, plats = infer_adapt_from_task("resize image to 1200 x 628")
    assert plats == ["LinkedIn"]  # existing no-platform fallback


def test_posts_for_founder_keeps_asset_id():
    out = posts_for_founder([{
        "platform": "LinkedIn",
        "copy": "Zavorik AI is live. Hire an AI department.",
        "asset_id": "104b8c87-da46-4f31-9554-5b67a52a2b35",
    }])
    assert out[0]["asset_id"] == "104b8c87-da46-4f31-9554-5b67a52a2b35"


def test_harvest_keeps_asset_id_from_whichever_duplicate_has_it():
    posts = harvest_social_posts({
        "actions": [
            {"social_posts": [
                {"platform": "LinkedIn", "copy": "Same caption here."},
            ]},
            {"social_posts": [
                {"platform": "LinkedIn", "copy": "Same caption here.",
                 "asset_id": "aaaa1111-bbbb-cccc-dddd-eeeeffff0000"},
            ]},
        ],
    })
    assert posts and posts[0]["asset_id"].startswith("aaaa1111")


def test_posts_wrong_publish_language_flags_hinglish_caption():
    from app.agents.marketing.content_base import ContentBaseAgent

    a = ContentBaseAgent.__new__(ContentBaseAgent)
    a._task = (
        deliverable_language_block(
            "linkedin pe daal de yaar", "create LinkedIn post")
        + "create LinkedIn post"
    )
    hinglish = [{"platform": "LinkedIn",
                 "copy": "Hum lekar aaye hain ek AI operating system jo aapke department ko staff karta hai."}]
    english = [{"platform": "LinkedIn",
                "copy": "Zavorik AI is live. Hire an AI department on one platform."}]
    assert a.posts_wrong_publish_language(hinglish)
    assert not a.posts_wrong_publish_language(english)


def test_empty_adapt_is_not_a_card():
    assert posts_for_founder([{"platform": "LinkedIn", "copy": ""}]) == []
    assert harvest_social_posts({"actions": []}) is None


def test_harvest_assets_from_social_posts_when_assets_list_empty():
    from app.agents.ceo.delegation_result import _harvest_assets

    assets = _harvest_assets({
        "assets": [],
        "actions": [{
            "type": "adapt_posts_for_platforms",
            "social_posts": [{
                "platform": "LinkedIn",
                "copy": "Zavorik AI is live.",
                "asset_id": "104b8c87-da46-4f31-9554-5b67a52a2b35",
            }],
        }],
    })
    assert len(assets) == 1
    assert assets[0]["asset_id"].startswith("104b8c87")
    assert assets[0]["url"].endswith("/file")
