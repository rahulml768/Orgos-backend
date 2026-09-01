"""
Craft signals - a mirror, not a verdict.

The ai_likeness composite is meaningless: it grades exactly the three traits `humanize`
is prompted to change, so it collapsed to 8/100 on a draft ZeroGPT scored 70.5% AI. Its
COMPONENTS, reported raw, are honest - measured on real production drafts:

    draft                       composite   craft says
    Blake #2   (reads bot)          22      mechanical, robotic     <- craft right
    Mindra     (reads bot)          33      mechanical, robotic     <- craft right
    Blake #5   (humanise ran)        9      varied, natural         <- craft right

The composite said "fine" for two drafts that obviously read like a bot. The components
did not. Thresholds here are measured off those drafts, not guessed.
"""

import pytest

from app.services.content.content_quality import _CONTRACTION, ai_likeness, craft_signals

BOT = (
    "We build custom websites for performance and conversion. Every project starts with "
    "user journey mapping and ends with clean code. We handle ongoing maintenance and "
    "updates so your site stays current. Our team reads site plans and manages waste. "
    "We deliver apps that solve real business problems for your organization today. "
    "Our process begins with a discovery phase that maps your current position. "
    "We then design clean layouts and integrate essential features for your business. "
    "Every engagement includes reporting tied to the metrics that matter most. "
    "We stay current with platform changes but never chase trends without reason. "
    "Our recommendations are tested against your specific goals and available budget. "
    "The result is a site that ranks better and requires less ongoing maintenance. "
    "We work with businesses that need clear strategies and reliable execution today."
)
HUMAN = (
    "Most teams overthink this. They really do. I watched a startup burn six months "
    "building a feature nobody asked for, because the founder was sure he knew best. "
    "Here's what works: ship small, listen hard, fix fast. Talk to ten customers this "
    "week. Not a survey. Real calls. You'll learn more in an hour than in a whole "
    "quarter of guessing. That's the trick. And it isn't complicated - it's just "
    "uncomfortable, which is why nobody does it. Don't overthink the process. "
    "We're all guilty of it. I'd rather ship something rough that teaches me something "
    "than polish a guess for a quarter. That's the whole game, honestly."
)


# ── The possessive bug ───────────────────────────────────────────────────────
def test_possessives_are_not_contractions():
    """Regression: `\\w+'(t|re|s|ll|ve|d|m)` counted "today's" and "the company's" as
    conversational voice, so the known-AI fixture measured 0.20 contractions/sentence -
    as chatty as real writing."""
    assert _CONTRACTION.findall("In today's market the company's team delivers.") == []


def test_real_contractions_still_count():
    for s in ("we're", "don't", "it's", "that's", "you'll", "I've", "I'd", "I'm", "here's"):
        assert _CONTRACTION.findall(f"and {s} fine"), f"{s} should count"


# ── Signals track how the prose actually reads ───────────────────────────────
def test_bot_prose_reads_mechanical_and_robotic():
    c = craft_signals(BOT)
    assert c["burstiness_reads"].startswith("mechanical")
    assert c["contractions_reads"] == "robotic"


def test_human_prose_reads_natural():
    c = craft_signals(HUMAN)
    assert c["contractions_reads"] == "natural"


def test_cliches_are_named_not_just_counted():
    """Naming them is the point - a count doesn't tell you what to delete."""
    c = craft_signals(BOT + " Furthermore, we leverage robust and seamless solutions.")
    assert c["cliche_hits"] >= 3
    assert "leverage" in c["cliches"]


def test_burstiness_is_withheld_when_the_text_is_too_short():
    """pstdev over a handful of sentences is noise - the repo's own 5-sentence AI fixture
    and 9-sentence human fixture scored 6.2 vs 6.0, i.e. indistinguishable. A signal that
    can't mean anything yet must say so rather than print a number."""
    c = craft_signals("Short piece. Only a few sentences here. Not enough to measure.")
    assert c["burstiness"] is None
    assert c["burstiness_reads"] == "too short to measure"


def test_empty_text_has_no_signals():
    assert craft_signals("") == {}
    assert craft_signals(None) == {}


# ── The composite still discriminates on the fixtures it was built for ───────
def test_composite_invariants_survive_the_contraction_fix():
    assert ai_likeness(BOT) > ai_likeness(HUMAN)
