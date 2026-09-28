"""A written article reaches the founder in the writer's exact words, at a real length."""

from app.agents.ceo.delegation_result import _article_card_from_actions, _harvest_articles
from app.agents.marketing.content_base import ContentBaseAgent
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
    assert w._default_blog_words({}, "blog") == 1500
    assert w._default_blog_words({"median_words": 600}, "blog") == 1200
    assert w._default_blog_words({"median_words": 1800}, "blog") == 1800
    assert w._default_blog_words({"median_words": 9000}, "blog") == 2200
    assert w._default_blog_words({}, "website") == 1000


def test_writer_brief_bans_template_labels_and_keeps_grounding():
    system = ContentWriter._WRITER_SYSTEM
    assert "'Action:'" in system and "Frequently Asked Questions" in system
    w = ContentWriter.__new__(ContentWriter)
    brief = w._blog_brief("Topic", "kw", ["a", "b"], "", "professional", "", 1500)
    assert "CLIENT block" in brief and "1500 words" in brief


def _blog_writer(draft: str, final: str):
    from unittest.mock import Mock
    w = object.__new__(ContentWriter)
    w._task = "Write a blog"
    w._auto_save = Mock()
    w._search_web = Mock(return_value="")
    w._serp_structure = Mock(return_value={})
    w._guidance_block = Mock(return_value="")
    w._client_site_brief = Mock(return_value="")
    w._target_words = Mock(return_value=None)
    w._grounded_context = Mock(return_value="")
    w._blog_outline = Mock(return_value={"title": "Outline title"})
    w._draft_article = Mock(return_value=draft)
    w._humanize_publish = Mock(return_value={
        "final": final, "ai_score_before": 0, "ai_score_after": 0,
        "grammar_issues_fixed": 0, "humanise_rounds": 1, "passed": False,
        "word_count": 1500, "word_count_target": 1200, "word_count_met": True})
    return w


def test_founders_headline_is_the_h1_and_survives_a_pass_that_drops_its_hash(monkeypatch):
    monkeypatch.setenv("CONTENT_PIPELINE", "full")     # the multi-pass gate's own path
    topic = "What Do Homeowners Often Overlook?"
    w = _blog_writer(f"# {topic} | Demolition Services\n\nBody.",
                     f"{topic}\n\nBody after every pass.")
    result, action = w._write_blog_post({"topic": topic})
    assert result["content"].startswith(f"# {topic}\n")
    assert "| Demolition" not in result["content"]
    assert action["article"]["markdown"] == result["content"]


def test_a_four_sentence_paragraph_is_left_alone_and_a_long_sentence_limit_is_real():
    agent = ContentBaseAgent.__new__(ContentBaseAgent)
    para = "One short line. Then a second one. A third follows here. And a fourth."
    assert agent._break_long_paragraphs(para, {}) == para
    assert ContentBaseAgent._LONG_SENTENCE_WORDS >= 30
