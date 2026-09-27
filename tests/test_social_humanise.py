"""Social captions get the human-touch pass every other piece of copy already had."""

from __future__ import annotations

import inspect

from app.agents.marketing.content_writer import ContentWriter
from app.agents.marketing.social_media_manager import SocialMediaManager


def _writer(rewrite):
    w = ContentWriter.__new__(ContentWriter)
    calls: list[list[str]] = []

    def fake(items, *, destination="blog"):
        assert destination == "social_post"
        calls.append(list(items))
        return rewrite(items)

    w._humanize_items = fake  # type: ignore[method-assign]
    return w, calls


def test_rewrites_copy_only_in_small_batches():
    w, calls = _writer(lambda items: [f"human {t}" for t in items])
    posts = [{"platform": "LinkedIn", "copy": f"post {i}", "hashtags": "#ai"} for i in range(7)]
    out = w.humanize_social(posts)
    assert [len(c) for c in calls] == [3, 3, 1]
    assert all(p["copy"].startswith("human post") for p in out)
    assert all(p["hashtags"] == "#ai" and p["platform"] == "LinkedIn" for p in out)


def test_no_dash_ships_even_when_the_rewrite_fails():
    # _humanize_items hands the originals back on failure; the dashes still go.
    w, _ = _writer(lambda items: items)
    posts = [{"platform": "LinkedIn", "copy": "Hiring is slow — and it costs you.\n\nRan 2020–2021."}]
    copy = w.humanize_social(posts)[0]["copy"]
    assert "—" not in copy and "–" not in copy
    assert "2020-2021" in copy


def test_empty_captions_are_left_alone():
    w, calls = _writer(lambda items: items)
    posts = [{"platform": "LinkedIn", "copy": ""}, "not a post"]
    assert w.humanize_social(posts) == posts
    assert calls == []


def test_linkedin_brief_asks_for_a_first_line_that_earns_see_more():
    src = inspect.getsource(ContentWriter.social_shape_brief)
    assert "see more" in src and "FIRST LINE" in src


def test_both_writers_humanise_after_growing():
    for fn in (ContentWriter._write_social_posts, SocialMediaManager._adapt_posts_for_platforms):
        src = inspect.getsource(fn)
        assert src.index("grow_thin(") < src.index("humanize_social(") < src.index("enforce_post_limits(")


# ── What the first real launch-week set got wrong ────────────────────────────

def _checker(sources=""):
    w = ContentWriter.__new__(ContentWriter)
    w.claim_sources = lambda: sources  # type: ignore[method-assign]
    w._task = "Write 3 LinkedIn posts for this week"
    return w


def test_invented_result_and_waitlist_are_cut_and_reported():
    w = _checker("Free during early access, no card needed.")
    posts = [{"platform": "LinkedIn", "copy":
              "Founders juggle too many tools.\n\n"
              "In our early-access cohort, the AI organisation boosted lead generation by 35 % "
              "in the first month. You stay in control.\n\n"
              "Join the waitlist for a personal demo."}]
    report = w.drop_invented_specifics(posts)
    copy = posts[0]["copy"]
    assert "35" not in copy and "waitlist" not in copy.lower()
    assert "Founders juggle too many tools." in copy and "You stay in control." in copy
    assert len(report[0]["removed"]) == 2


def test_figures_and_waitlist_on_file_are_kept():
    w = _checker("Join our waitlist. 35% of beta users replied within a day.")
    posts = [{"platform": "LinkedIn", "copy": "35% replied within a day. Join the waitlist."}]
    assert w.drop_invented_specifics(posts) == []


def test_not_an_ad_brief_turns_the_announcement_off():
    brief = "Write 3 LinkedIn posts for this week for our early-access launch. " \
            "Founder voice. Mostly useful for founders, not ads about us."
    assert ContentWriter.brief_rules_out_announcement(brief)
    assert not ContentWriter.brief_rules_out_announcement("Announce our launch on LinkedIn")
    src = inspect.getsource(SocialMediaManager._adapt_posts_for_platforms)
    assert "brief_rules_out_announcement" in src


def test_tagline_repeated_across_one_platforms_posts_is_kept_once():
    tag = "Don't build agents. Build organisations."
    posts = [
        {"platform": "LinkedIn", "copy": f"First point here.\n\n{tag}"},
        {"platform": "LinkedIn", "copy": f"Second point here.\n\n{tag}"},
        {"platform": "Twitter", "copy": f"Short take. {tag}"},
    ]
    ContentWriter.dedupe_within_platform(posts)
    assert tag in posts[0]["copy"]
    assert "Build organisations" not in posts[1]["copy"] and "Second point here." in posts[1]["copy"]
    assert tag in posts[2]["copy"]


def test_non_breaking_hyphens_become_plain_ones():
    assert ContentWriter.plain_social("Early‑access, AI‑driven") == "Early-access, AI-driven"


def test_a_list_between_two_dashes_becomes_brackets():
    out = ContentWriter._strip_em_dashes(
        "A stack of point solutions — copy generators, SEO tools, dashboards — each with a login.")
    assert out == "A stack of point solutions (copy generators, SEO tools, dashboards) each with a login."


# ── "1 with image and 2 with no images" is a mixed pack, not a text-only one ──

def test_a_mixed_pack_still_gets_its_one_image():
    """Live: '3 LinkedIn posts, 1 with image and 2 other are with no images' - the
    marker 'no images' made the whole pack text-only and Jordan was never assigned."""
    from app.agents.brief_checks import visual_requested, wholly_text_only
    from app.agents.marketing.director import add_missing_designer
    ask = ("can you provide me linkedin post for new start as i am going to market my "
           "product and 1 with image and 2 other are with no images")
    assert not wholly_text_only(ask) and visual_requested(ask)
    team = [{"role": "creative_designer"}, {"role": "content_writer"}]
    subs = add_missing_designer(ask, [{"role": "content_writer", "task": "write 3"}], team)
    assert any(s["role"] == "creative_designer" for s in subs)


def test_a_genuinely_text_only_ask_stays_text_only():
    from app.agents.brief_checks import visual_requested, wholly_text_only
    for ask in ("3 LinkedIn posts, text only, no images", "caption only please, no image"):
        assert wholly_text_only(ask) and not visual_requested(ask), ask


def test_designer_is_briefed_for_one_image_not_three():
    from app.agents.marketing.director import apply_social_pack_brief, requested_image_count
    # The founder's words, typos and all.
    ask = ("can you provide me linkdin post for new start as i am goin to marekt my "
           "rpodiuct and 1 with image and 2 other are with no imaegs")
    from app.agents.brief_checks import social_pack_request, visual_requested
    assert social_pack_request(ask) and visual_requested(ask)
    assert requested_image_count(ask, 3) == 1
    assert requested_image_count("3 linkedin posts with images", 3) == 3
    subs = [{"role": "content_writer", "task": "write"},
            {"role": "creative_designer", "task": "draw"},
            {"role": "social_media_manager", "task": "package"}]
    out = {s["role"]: s["task"] for s in apply_social_pack_brief(ask, subs)}
    assert "post 1 ONLY" in out["creative_designer"]
    assert "post 1 only" in out["social_media_manager"]
