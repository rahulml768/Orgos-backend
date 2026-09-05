"""Regression checks for the director → Blake → Quinn social path."""

from app.agents.marketing.content_writer import ContentWriter
from app.agents.ceo.agent import CeoAgent


def _writer(website: str = "https://agentra.live"):
    writer = ContentWriter.__new__(ContentWriter)
    writer._company_website = lambda: website
    return writer


def test_generated_same_host_path_is_replaced_with_verified_homepage():
    writer = _writer()
    posts = writer.ground_social_urls([{
        "platform": "LinkedIn",
        "copy": "Meet the team at agentra.live/registry.",
        "cta": "Visit https://agentra.live/registry",
    }])
    assert posts[0]["copy"] == "Meet the team at https://agentra.live."
    assert posts[0]["cta"] == "Visit https://agentra.live"


def test_decorative_launch_emoji_is_removed_unless_requested():
    writer = _writer()
    posts = writer.ground_social_urls([{
        "platform": "LinkedIn",
        "copy": "🚀 We're thrilled to announce seven agents.",
    }], "Write the launch post")
    assert posts[0]["copy"].startswith("We're")

    wanted = writer.ground_social_urls([{
        "platform": "LinkedIn",
        "copy": "🚀 Seven agents.",
    }], "Use one launch emoji")
    assert wanted[0]["copy"].startswith("🚀")


def test_founder_supplied_exact_url_is_kept():
    writer = _writer()
    posts = writer.ground_social_urls([{
        "platform": "LinkedIn",
        "copy": "See https://agentra.live/registry",
    }], "Use https://agentra.live/registry in the post")
    assert posts[0]["copy"].endswith("https://agentra.live/registry")


def test_generated_foreign_url_is_removed():
    writer = _writer()
    posts = writer.ground_social_urls([{
        "platform": "Twitter",
        "copy": "Read more at made-up.example.com/launch",
    }])
    assert "made-up.example.com" not in posts[0]["copy"]


def test_missing_twitter_is_recovered_without_rewriting_linkedin():
    writer = _writer()
    writer._llm_json_ctx = lambda *args, **kwargs: {
        "posts": [{
            "platform": "Twitter",
            "copy": "Seven agents. One operating layer.",
            "hashtags": "#AI",
        }]
    }
    linkedin = {"platform": "LinkedIn", "copy": "The full launch story."}
    posts = writer.ensure_social_platforms(
        [linkedin], ["Twitter", "LinkedIn"], topic="launch",
    )
    assert posts[0] is linkedin
    assert [writer.canonical_social_platform(p["platform"]) for p in posts] == [
        "linkedin", "twitter",
    ]


def test_plain_social_removes_markdown_emphasis():
    assert ContentWriter.plain_social(
        "We're **live** with seven agents."
    ) == "We're live with seven agents."


def test_markdown_link_label_is_not_a_placeholder():
    alex = CeoAgent.__new__(CeoAgent)
    assert not alex._has_placeholder_data({
        "reply": "[Explore the registry](https://agentra.live)"
    })
    assert alex._has_placeholder_data({"reply": "Hello [Partner Name]"})


def test_change_claim_judge_distinguishes_draft_copy_from_side_effect():
    import inspect

    prompt_source = inspect.getsource(CeoAgent._claimed_a_change)
    assert "COPY INSIDE A DRAFT IS NOT A REPORT" in prompt_source

    alex = CeoAgent.__new__(CeoAgent)
    assert alex._claimed_a_change(
        "Seven AI agents are now live.",
        [{"type": "department_delegated", "social_posts": [{
            "platform": "LinkedIn", "copy": "Seven AI agents are now live.",
        }]}],
    ) == ""
