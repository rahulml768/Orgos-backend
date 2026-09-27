"""Accepting the deep-dive offer goes back to the specialist who ran the audit."""

from app.agents.intent_router import _is_deep_dive_offer, _accepts_deep_dive

# What the founder actually sees after an audit. The deterministic hand-back replaced the
# model's wording with a summary of the published report, and the "Want the Deep Dive
# report?" prompt lives in the card the chat renders beside it - so the offer wording is
# nowhere in the message the router reads.
HANDBACK = (
    "SEO Executive Report - nucleoanalytics.com\n\n"
    "Overall 77/100 - Critical 0 - Warnings 11 - Pages 20\n\n"
    "Every line above is copied from the report itself; open it below for the full styled "
    "breakdown with sources. Want me to action any of the recommendations?"
)


def test_the_hand_back_does_not_mention_the_deep_dive():
    """The premise of the bug: looking for the offer in the last message finds nothing, so
    "Yes, show the Deep Dive report" was read as a research request and sent to the
    research analyst as a brief."""
    assert not _is_deep_dive_offer(HANDBACK)
    assert _accepts_deep_dive("Yes, show the Deep Dive report")


def test_the_audit_itself_is_the_signal_that_survives():
    """The hand-back names the published report, and that is what the guard now keys on."""
    import re

    assert re.search(r"\bseo\b", HANDBACK, re.I) and re.search(r"\b(audit|report)\b", HANDBACK, re.I)


def test_declining_is_not_an_acceptance():
    for no in ("No, executive report is enough", "no thanks", "nahi", "skip it"):
        assert not _accepts_deep_dive(no), no


def test_a_fresh_request_is_not_an_acceptance():
    """Long messages are new work, not an answer to the offer."""
    assert not _accepts_deep_dive(
        "yes and also please write me a full competitor dossier on ahrefs plus a landing "
        "page for the new pricing tier, then email it to the team")
