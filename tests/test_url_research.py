"""
A pasted link must be RESEARCHED, not turned into an interview.

Regression: given "give me 1000 words for https://nucleoanalytics.com/", Alex replied
"Can you share what the company does, its target audience, differentiators…" — asking the
user to describe a page she could simply read. The user handed over the link precisely so
they would not have to answer that.

The prompt already said to research first; a prompt rule alone doesn't hold on a model
that asks/narrates instead of volunteering tool calls. So the link is detected in code and
the first tool call is forced.

Second half of the rule matters just as much: a competitor product "researched" this same
domain, found nothing, and then invented an entire data-warehousing consultancy from the
company's NAME. Empty research must produce an honest "I found nothing", never a polished
page about a business that doesn't exist.
"""

import pytest

from app.agents.ceo_agent import _first_url, _url_research_nudge


@pytest.mark.parametrize("text,expected", [
    ("can you give me content of 1000 words for this webiste https://nucleoanalytics.com/",
     "https://nucleoanalytics.com/"),
    ("research www.mindra.co for me", "www.mindra.co"),
    ("check https://example.com/page?a=1 please", "https://example.com/page?a=1"),
    ("is it (https://x.com/y) good?", "https://x.com/y"),          # closing paren not part of url
    ("look at https://a.com.", "https://a.com"),                    # trailing sentence period
    ("hey how are my teams doing?", None),
    ("write a blog about seo", None),
    ("", None),
    (None, None),
])
def test_first_url(text, expected):
    assert _first_url(text) == expected


def test_nudge_fires_on_a_link():
    n = _url_research_nudge("give me content for https://nucleoanalytics.com/")
    assert n is not None
    assert "https://nucleoanalytics.com/" in n


def test_nudge_forbids_interviewing_the_user_about_their_own_link():
    n = _url_research_nudge("write copy for https://nucleoanalytics.com/")
    assert "must NOT ask the user to describe it" in n
    assert "analyze_competitor" in n


def test_nudge_forbids_inventing_the_business_from_the_name():
    """Empty research -> say so. Never infer services/clients/markets from the name."""
    n = _url_research_nudge("write copy for https://nucleoanalytics.com/")
    assert "returns nothing usable" in n
    assert "SAY THAT PLAINLY" in n


def test_no_nudge_without_a_link():
    assert _url_research_nudge("how are my teams doing?") is None
    assert _url_research_nudge("") is None
    assert _url_research_nudge(None) is None
