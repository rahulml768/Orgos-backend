"""Judge helpers for the 25 Jordan live cases — no network."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from live_jordan_25 import CASES, ok_live, ok_route


def test_there_are_exactly_25_cases():
    assert len(CASES) == 25


def test_post_with_image_requires_jordan_and_quinn_flags():
    posts = [c for c in CASES if c.need_jordan and c.need_quinn]
    assert len(posts) >= 6
    assert all(c.role is None for c in posts)


def test_traps_do_not_require_jordan():
    deck = next(c for c in CASES if "slide deck" in c.msg.lower())
    page = next(c for c in CASES if "landing page" in c.msg.lower())
    comments = next(c for c in CASES if "comments check" in c.msg.lower())
    assert deck.role == "presentation_specialist" and not deck.need_jordan
    assert page.role == "demand_gen_specialist" and not page.need_jordan
    assert comments.need_quinn and not comments.need_jordan


def test_ok_route_rejects_quinn_solo_on_visual_post():
    case = CASES[0]
    assert ok_route(case, "delegate", "social_media_manager") is False
    assert ok_route(case, "delegate", None) is True
    assert ok_route(case, "delegate", "creative_designer") is True
    assert ok_route(case, "propose_workflow", None) is True


def test_ok_live_post_needs_jordan_in_who():
    case = CASES[0]
    assert ok_live(case, {
        "action": "delegate", "role": "social_media_manager",
        "who": ["social_media_manager"], "error": "", "reply": "queued",
    }) is False
    assert ok_live(case, {
        "action": "delegate", "role": None,
        "who": ["creative_designer", "social_media_manager"],
        "error": "", "reply": "post + image",
    }) is True
    assert ok_live(case, {
        "action": "delegate", "role": None,
        "who": ["creative_designer"],
        "error": "", "reply": "graphic stored",
    }) is True
    assert ok_live(case, {
        "action": "delegate", "role": None,
        "who": ["marketing_director"],
        "error": "", "reply": "handing to marketing",
    }) is False


def test_campaign_package_may_land_on_director():
    case = next(c for c in CASES if "Campaign creative package" in c.msg)
    assert case.need_jordan and case.role is None
    assert ok_route(case, "delegate", None) is True
    assert ok_route(case, "delegate", "creative_designer") is True
    assert ok_route(case, "delegate", "social_media_manager") is False


def test_ok_live_comments_stay_on_quinn():
    case = next(c for c in CASES if c.need_quinn and not c.need_jordan)
    assert ok_live(case, {
        "action": "delegate", "role": "social_media_manager",
        "who": ["social_media_manager"], "error": "", "reply": "inbox",
    }) is True
    assert ok_live(case, {
        "action": "delegate", "role": "social_media_manager",
        "who": ["social_media_manager", "creative_designer"],
        "error": "", "reply": "inbox + extra image",
    }) is False
