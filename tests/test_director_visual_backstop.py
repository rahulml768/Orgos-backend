"""A post that was asked for with an image, and came back without one.

Reported from the running product. "Instagram ke liye ek post banao — image bhi chahiye"
routed correctly: the router sent it to the Marketing DEPARTMENT rather than one
specialist, and the task text it passed on said "including an image". The director then
planned a single content_writer sub-task, and what reached the founder was copy plus a
suggestion chip reading "Design the Instagram image for Zavorik".

So the product answered a request to MAKE something by proposing to make it - the same
shape as an assistant saying "I'll connect Gmail for you" and calling nothing.

On Instagram this is not cosmetic. There is no text-only post, so that copy could never
have been published, and nothing in the reply said so.

The director's own prompt already demands a creative_designer sub-task when the task
mentions images; it did not obey. Because the plan is checkable against that instruction
after the fact - a visual was asked for, the team has someone who makes visuals, nobody
was assigned - the repair is deterministic, and lives beside the presentation backstop
that already does the reverse.
"""

import pytest

from app.agents.marketing.director import add_missing_designer

TEAM = [{"role": "content_writer"}, {"role": "creative_designer"},
        {"role": "social_media_manager"}]
WRITER_ONLY = [{"role": "content_writer", "task": "draft the copy"}]


def roles(sub_tasks):
    return [s["role"] for s in sub_tasks]


@pytest.mark.parametrize("task", [
    # The one that was actually reported, and the English the router produced from it.
    "Create an Instagram post about what Zavorik does, including an image",
    "Make an Instagram post about what Zavorik does with an image",
    "Write a LinkedIn post and a graphic to go with it",
    "We need a carousel for the launch",
    "Blog post with a banner",
])
def test_a_requested_visual_always_gets_a_maker(task):
    assert "creative_designer" in roles(add_missing_designer(task, WRITER_ONLY, TEAM)), task


def test_the_writer_is_not_replaced_only_joined():
    """The copy still has to be written. This adds the missing half; it does not swap one
    craft for another."""
    out = roles(add_missing_designer("IG post, including an image", WRITER_ONLY, TEAM))
    assert out == ["content_writer", "creative_designer"]


def test_the_added_task_carries_what_was_asked_for():
    """A sub-task reading "make an image" tells the designer nothing. The founder's own
    words are the brief."""
    out = add_missing_designer("IG post about our launch, with an image", WRITER_ONLY, TEAM)
    added = out[-1]
    assert "our launch" in added["task"]
    assert added["depends_on"] is None


def test_a_plan_that_already_has_a_designer_is_untouched():
    plan = WRITER_ONLY + [{"role": "creative_designer", "task": "make it"}]
    assert roles(add_missing_designer("with an image", plan, TEAM)) == roles(plan)


@pytest.mark.parametrize("task", [
    "Write a LinkedIn post about our launch",
    "Draft a blog on AI departments",
    "Plan next month's posting calendar",
    "",
])
def test_text_only_work_gets_no_designer(task):
    """It must not conjure an artist for every piece of copy - an uninvited maker is
    exactly the bug the presentation backstop next to it exists to prevent."""
    assert roles(add_missing_designer(task, WRITER_ONLY, TEAM)) == ["content_writer"]


def test_nothing_is_added_when_the_department_has_no_designer():
    """A sub-task for a seat nobody fills is a gap pretending to be a plan. Better that
    the gap stays visible than that work is routed into an empty chair."""
    out = add_missing_designer("with an image", WRITER_ONLY, [{"role": "content_writer"}])
    assert roles(out) == ["content_writer"]


def test_it_is_wired_into_the_planner():
    """A repair nothing calls is a repair that never runs."""
    import inspect

    from app.agents.marketing.director import MarketingDirector
    src = inspect.getsource(MarketingDirector._decompose_task)
    assert "add_missing_designer" in src
    assert "add_missing_writer" in src
    assert "apply_social_pack_brief" in src


# ── Instagram implies a visual + writer ───────────────────────────────────────

from app.agents.marketing.director import (
    add_missing_writer,
    add_missing_social_manager,
    repair_social_subtasks,
    requested_social_platforms,
)
from app.agents.brief_checks import platform_post_implies_visual


def test_instagram_post_implies_visual_without_saying_image():
    assert platform_post_implies_visual("can you create a instagram post for zavorik")
    assert platform_post_implies_visual("Create an Instagram post about our launch")
    assert not platform_post_implies_visual("Write a LinkedIn post about our launch")
    assert not platform_post_implies_visual("Instagram caption only, text-only please")


def test_instagram_post_gets_jordan_even_without_image_word():
    """Live failure: 'create an Instagram post for Zavorik' → Quinn alone, no Jordan."""
    out = roles(add_missing_designer(
        "can you create a instagram post for zavorik",
        WRITER_ONLY, TEAM,
    ))
    assert "creative_designer" in out


def test_quinn_alone_gets_blake_for_platform_post():
    quinn_only = [{"role": "social_media_manager", "task": "adapt and schedule"}]
    out = roles(add_missing_writer(
        "Create an Instagram post for Zavorik",
        quinn_only, TEAM,
    ))
    assert out[0] == "content_writer"
    assert "social_media_manager" in out


def test_full_instagram_backstop_chain():
    """Empty/wrong plan for an IG post ends as Blake + Jordan + Quinn."""
    task = "can you create a instagram post for zavorik"
    plan = [{"role": "social_media_manager", "task": "do the post"}]
    plan = add_missing_writer(task, plan, TEAM)
    plan = add_missing_designer(task, plan, TEAM)
    plan = add_missing_social_manager(task, plan, TEAM)
    r = roles(plan)
    assert "content_writer" in r
    assert "creative_designer" in r
    assert "social_media_manager" in r


def test_twitter_and_linkedin_are_both_preserved_in_subtasks():
    task = "Make the seven-agent launch post for X/Twitter or LinkedIn"
    plan = [
        {"role": "content_writer", "task": "Draft launch copy", "depends_on": None},
        {"role": "social_media_manager", "task": "Adapt the draft",
         "depends_on": "content_writer"},
    ]
    assert requested_social_platforms(task) == ["Twitter", "LinkedIn"]
    fixed = repair_social_subtasks(task, plan)
    assert "write_social_posts" in fixed[0]["task"]
    assert "Twitter" in fixed[0]["task"] and "LinkedIn" in fixed[0]["task"]
    assert "adapt_posts_for_platforms" in fixed[1]["task"]
    assert "Twitter" in fixed[1]["task"] and "LinkedIn" in fixed[1]["task"]


def test_dimensions_do_not_turn_x_into_twitter():
    assert requested_social_platforms("Make an image 1200 x 628") == []


# ── A post is not a page ────────────────────────────────────────────────────────

from app.agents.marketing.director import keep_posts_away_from_the_page_builder

SAGE_ONLY = [{"role": "demand_gen_specialist", "task": "build it"}]


@pytest.mark.parametrize("task", [
    # The exact request that produced a landing page, and its English form.
    "Instagram ke liye ek post banao - Zavorik kya karta hai uspe. Image bhi chahiye.",
    "Create an Instagram post about what Zavorik does",
    "Write a LinkedIn post about our launch",
    "Make a reel for Instagram",
])
def test_a_social_post_never_goes_to_the_page_builder(task):
    """Reported: asking for an Instagram post produced a LANDING PAGE, with a
    landing-page spreadsheet attached. Nothing errored - the wrong specialist did their
    own job perfectly, which is why a prompt clause alone did not catch it."""
    assert roles(keep_posts_away_from_the_page_builder(task, SAGE_ONLY)) == ["content_writer"]


@pytest.mark.parametrize("task", [
    "build a landing page for the launch",
    "create the homepage",
    # Naming a platform does not make a page into a post.
    "build a landing page and we'll share it in a linkedin post",
])
def test_a_real_page_request_stays_with_the_page_builder(task):
    """The clause exists for a reason - narrowing it must not take Sage's actual work
    away."""
    assert roles(keep_posts_away_from_the_page_builder(task, SAGE_ONLY)) \
        == ["demand_gen_specialist"]


@pytest.mark.parametrize("task", [
    "run instagram ads for us",
    "what should our linkedin strategy be",
    "improve the signup funnel",
])
def test_platform_work_that_is_not_a_post_is_left_alone(task):
    """A bare platform name is not a post. Sweeping those in would move real demand-gen
    work off the person who owns it."""
    assert roles(keep_posts_away_from_the_page_builder(task, SAGE_ONLY)) \
        == ["demand_gen_specialist"]


def test_other_roles_in_the_plan_are_untouched():
    plan = [{"role": "content_writer", "task": "copy"},
            {"role": "creative_designer", "task": "image"}]
    assert roles(keep_posts_away_from_the_page_builder("instagram post", plan)) \
        == ["content_writer", "creative_designer"]
