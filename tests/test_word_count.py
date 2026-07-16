"""
Word-count enforcement for content deliverables.

Regression: `word_count` was only ever interpolated into the writing prompt
("target length: ~1000 words") and nothing measured the result. A 1000-word brief
shipped at 624 words and the agent still reported "Word count is spot on at 998".
A number nobody counted is a number nobody should state.
"""

import pytest

from app.agents.marketing.content_base import (
    WORD_COUNT_TOLERANCE,
    count_words,
    parse_target_words,
    words_from_task,
)


def test_counts_plain_words():
    assert count_words("one two three") == 3


def test_empty_is_zero():
    assert count_words("") == 0
    assert count_words(None) == 0


def test_markdown_markers_are_not_words():
    """Headings, bullets and quote markers are structure, not prose."""
    assert count_words("# Heading\n- bullet one\n> quote") == 4


def test_punctuation_alone_is_not_a_word():
    # The bullet char in "A • B" must not inflate the count.
    assert count_words("Strategic Marketing • Custom Development") == 4


def test_hyphenated_and_contracted_count_once():
    assert count_words("We're end-to-end.") == 2


@pytest.mark.parametrize("raw,expected", [
    ("1000", 1000),
    (1500, 1500),
    ("~1200 words", 1200),
    ("about 800 words please", 800),
    (None, None),
    ("lots", None),
    ("", None),
])
def test_parse_target_words(raw, expected):
    assert parse_target_words(raw) == expected


@pytest.mark.parametrize("task,expected", [
    ("Add 1000 words of formal content to https://nucleoanalytics.com/", 1000),
    ("Write 1000 words of formal, professional content for the site", 1000),
    ("write a 1,200-word article about SEO", 1200),
    ("produce a ~800 word landing page", 800),
    ("write a 1500word post", 1500),
    ("write a blog post about SEO", None),
    ("", None),
    (None, None),
])
def test_words_from_task(task, expected):
    """Regression: `word_count` is an OPTIONAL tool arg and the model kept omitting it.
    The user's "1000 words" lived in the task text, the arg arrived None, enforcement
    was skipped and a 1000-word brief shipped at 476 words. If the brief states a
    number, that number is the target — filled field or not."""
    assert words_from_task(task) == expected


def test_tolerance_band_is_tight_enough_to_catch_the_real_bug():
    """The shipped draft was 624 words against a 1000 target — that must read as
    'short' and trigger expansion, not pass as 'spot on'."""
    floor = int(1000 * WORD_COUNT_TOLERANCE)
    assert 624 < floor, "624 words must NOT satisfy a 1000-word target"
    assert 980 >= floor, "within ~5% of target should be accepted"
