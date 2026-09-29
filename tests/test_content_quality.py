"""Content quality gate - AI-likeness heuristic, meaning guard, and the polish
loop. Pure/mocked: no network, no LLM, no cost."""

import app.services.content.content_quality as cq
from app.services.content.content_quality import (ai_likeness)


AI_TEXT = (
    "In today's fast-paced world, it is important to note that businesses must leverage robust "
    "solutions. Furthermore, organizations should delve into seamless strategies. Moreover, companies "
    "need to navigate the ever-evolving landscape. It is important to note that success requires "
    "cutting-edge approaches. Furthermore, leaders must leverage data to drive growth in a seamless "
    "manner across all the departments and teams in the organization today and tomorrow."
)
HUMAN_TEXT = (
    "Most teams overthink this. They really do. I watched a startup burn six months building a feature "
    "nobody asked for, because the founder was sure he knew best. Here's what works: ship small, listen "
    "hard, fix fast. Talk to ten customers this week. Not a survey. Real calls. You'll learn more in an "
    "hour than in a whole quarter of guessing. That's the trick."
)


def test_ai_likeness_discriminates():
    """Ordering only. The absolute bands came from a stock-phrase list, removed: every
    list missed the next stock line (docs/content-quality-gate.md). The heuristic is
    reported, never acted on."""
    ai = ai_likeness(AI_TEXT)
    human = ai_likeness(HUMAN_TEXT)
    assert ai > human, f"AI text ({ai}) should score higher than human ({human})"


def test_ai_likeness_ignores_tiny_text():
    assert ai_likeness("Too short.") == 0


def test_headings_do_not_fake_burstiness():
    """Regression: `_SENT_SPLIT` only breaks on .!? and headings carry no terminal
    punctuation, so a heading merged into the next paragraph and manufactured fake
    sentence-length variance - a uniform corporate page scored as 'bursty' (human).
    Headings must be excluded from the prose measured."""
    prose = cq._prose_sentences(
        "Our Core Services\n\n"
        "We run programs that increase organic traffic and improve visibility. "
        "Our work covers audits, on-page optimization, and ongoing tracking.\n\n"
        "Website Development\n\n"
        "We create custom websites built for performance, security and conversion."
    )
    joined = " ".join(prose)
    assert "Our Core Services" not in joined
    assert "Website Development" not in joined
    assert len(prose) == 3, f"expected only the 3 real sentences, got {prose}"


def test_prose_sentences_keeps_short_real_sentences():
    """Short sentences WITH terminal punctuation are prose (high burstiness is the
    human signal we're measuring) - only unpunctuated labels get dropped."""
    prose = cq._prose_sentences("They really do. Not a survey. Real calls.")
    assert len(prose) == 3
