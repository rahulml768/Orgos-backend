"""A written article reaches the founder in the writer's exact words, at a real length."""

from app.agents.ceo.delegation_result import _article_card_from_actions, _harvest_articles
from app.agents.marketing.content_writer import ContentWriter

ARTICLE = ("# What Do Homeowners Often Overlook Before Starting a Tear-Down Project?\n\n"
           "Most tear-downs stall before the first wall comes down.\n\n"
           "## Frequently Asked Questions\n\n### Do I need a permit?\n\nYes, almost always.")


def _art(md=ARTICLE):
    return {"markdown": md, "writer": "Blake", "word_count": 1480, "notes": [],
            "quality_note": "AI score: not measured."}


def test_article_found_anywhere_in_the_delegation_tree_once():
    result = {"actions": [{"type": "write_blog_post", "article": _art()}],
              "delegations": [{"actions": [{"type": "write_blog_post", "article": _art()}]}]}
    assert [a["markdown"] for a in _harvest_articles(result)] == [ARTICLE]


def test_card_is_the_article_verbatim_with_its_writer_and_note():
    card = _article_card_from_actions(
        [{"type": "department_delegated", "articles": [_art()]}])
    assert ARTICLE in card
    assert card.startswith("Blake wrote this one (1480 words).")
    assert "_AI score: not measured._" in card


def test_no_card_without_an_article_or_when_posts_need_presenting():
    assert _article_card_from_actions([{"type": "department_delegated"}]) is None
    assert _article_card_from_actions([{
        "type": "department_delegated", "articles": [_art()],
        "social_posts": [{"platform": "linkedin", "copy": "Post."}]}]) is None


def test_unasked_length_follows_what_ranks_within_bounds():
    w = ContentWriter.__new__(ContentWriter)
    assert w._default_blog_words({}, "blog") == 1200
    assert w._default_blog_words({"median_words": 600}, "blog") == 1000
    assert w._default_blog_words({"median_words": 1300}, "blog") == 1300
    assert w._default_blog_words({"median_words": 9000}, "blog") == 1400
    assert w._default_blog_words({}, "website") == 1000


def test_word_limit_and_keyword_minimums():
    w = ContentWriter.__new__(ContentWriter)
    floor, ceiling, need = w._blog_limits(None, 1200, "demolition services",
                                          ["site cleanup", "lot preparation"])
    assert (floor, ceiling) == (1200, 1380)
    assert need == {"site cleanup": 2, "lot preparation": 2, "demolition services": 3}
    # Keywords we researched ourselves: the main one twice, each secondary once.
    assert w._blog_limits(None, 1200, "demolition services", ["site cleanup"],
                          researched=True)[2] == {"site cleanup": 1, "demolition services": 2}
    assert w._blog_limits(1000, 1200, "", [])[:2] == (1000, 1100)   # asked: +/-10%


def test_writer_brief_bans_template_labels_and_keeps_grounding():
    system = ContentWriter._WRITER_SYSTEM
    assert "same label" in system and "Frequently Asked Questions" in system
    # Principles only: a quoted phrase in the brief is one the model copies.
    assert "'Action:'" not in system and "In today's" not in system
    w = ContentWriter.__new__(ContentWriter)
    brief = w._blog_brief("Topic", "kw", ["a", "b"], "", "professional", "", 1500)
    assert "CLIENT block" in brief and "1500 words" in brief


