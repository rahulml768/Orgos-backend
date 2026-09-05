"""A founder saying 'make 3 posts' is a complete brief.

The cinematic shot-list prompt is a lab script. Paying users type 'Agentra ke
liye 3 posts banao' and the director, writer, designer and social manager are
supposed to invent channels, angles and pictures. These tests lock that path:
no ask-back for a picture description, no missing Jordan, no LinkedIn-only
collapse, drafts unless they asked to publish.
"""

from app.agents.brief_checks import (
    asked_to_publish, default_social_platforms, requested_post_count,
    social_pack_request, vague_visual_request,
)
from app.agents.marketing.director import (
    add_missing_designer, add_missing_social_manager, add_missing_writer,
    apply_social_pack_brief, keep_posts_away_from_the_page_builder,
    repair_social_subtasks, social_production_platforms,
)

TEAM = [
    {"role": "content_writer"},
    {"role": "creative_designer"},
    {"role": "social_media_manager"},
]
EMPTY_PLAN: list[dict] = []


def roles(sub_tasks):
    return [s["role"] for s in sub_tasks]


def _pack_plan(task: str, profile=None):
    plan = add_missing_writer(task, EMPTY_PLAN, TEAM)
    plan = add_missing_designer(task, plan, TEAM)
    plan = add_missing_social_manager(task, plan, TEAM)
    plan = repair_social_subtasks(task, plan, profile)
    return apply_social_pack_brief(task, plan, profile)


def test_make_three_posts_is_a_pack():
    assert social_pack_request("Make 3 posts for Agentra")
    assert social_pack_request("Agentra ke liye 3 posts banao")
    assert social_pack_request("make social posts for Agentra")
    assert requested_post_count("Make 3 posts for Agentra") == 3
    assert requested_post_count("teen posts banao") == 3
    assert requested_post_count("make posts for Agentra") == 3


def test_a_specified_linkedin_write_is_not_a_pack():
    """Already a named-platform brief — do not treat it as work to invent."""
    assert not social_pack_request("Write a LinkedIn post about our launch")
    assert not social_pack_request("Draft a blog post on AI departments")
    assert not social_pack_request("plan next month's posting calendar")
    assert not social_pack_request("job post for a senior engineer")


def test_pack_does_not_ask_what_the_picture_should_show():
    assert vague_visual_request("Make 3 posts for Agentra") is False
    assert vague_visual_request("make 3 posts with branded images") is False


def test_b2b_defaults_to_linkedin_and_x():
    assert default_social_platforms(None) == ["LinkedIn", "Twitter"]
    assert social_production_platforms("Make 3 posts for Agentra") == [
        "LinkedIn", "Twitter",
    ]
    assert default_social_platforms(
        {"company_category": "D2C beauty brand"}
    ) == ["Instagram", "LinkedIn"]


def test_named_platforms_still_win():
    assert social_production_platforms(
        "Make 3 posts for LinkedIn and Instagram"
    ) == ["LinkedIn", "Instagram"]


def test_pack_gets_blake_jordan_quinn():
    r = roles(_pack_plan("Make 3 posts for Agentra"))
    assert r == ["content_writer", "creative_designer", "social_media_manager"]


def test_text_only_pack_skips_jordan():
    r = roles(_pack_plan("Make 3 text-only posts for Agentra"))
    assert "creative_designer" not in r
    assert "content_writer" in r


def test_single_linkedin_write_still_skips_jordan():
    """Regression: a specified LinkedIn write is not a pack and stays copy-only."""
    plan = add_missing_designer(
        "Write a LinkedIn post about our launch",
        [{"role": "content_writer", "task": "draft the copy"}],
        TEAM,
    )
    assert roles(plan) == ["content_writer"]


def test_writer_is_told_to_invent_angles():
    plan = _pack_plan("Make 3 posts for Agentra")
    blake = next(s for s in plan if s["role"] == "content_writer")
    assert "INVENT the campaign" in blake["task"]
    assert "3 distinct posts" in blake["task"]
    assert "LinkedIn" in blake["task"] and "Twitter" in blake["task"]
    assert "write_social_posts" in blake["task"]


def test_jordan_is_told_to_invent_pictures():
    plan = _pack_plan("Make 3 posts for Agentra")
    jordan = next(s for s in plan if s["role"] == "creative_designer")
    assert "INVENT a distinct visual" in jordan["task"]
    assert "Do not ask" in jordan["task"]


def test_quinn_does_not_publish_a_pack_by_default():
    assert asked_to_publish("Make 3 posts for Agentra") is False
    plan = _pack_plan("Make 3 posts for Agentra")
    quinn = next(s for s in plan if s["role"] == "social_media_manager")
    assert "Drafts only" in quinn["task"]
    assert "do not publish" in quinn["task"].lower()


def test_pack_is_not_a_landing_page():
    sage = [{"role": "demand_gen_specialist", "task": "build it"}]
    assert roles(keep_posts_away_from_the_page_builder(
        "Make 3 posts for Agentra", sage,
    )) == ["content_writer"]


def test_it_is_wired_into_the_planner():
    import inspect
    from app.agents.marketing.director import MarketingDirector
    src = inspect.getsource(MarketingDirector._decompose_task)
    assert "apply_social_pack_brief" in src
    assert "social_pack_request" in src
