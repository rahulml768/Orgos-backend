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
