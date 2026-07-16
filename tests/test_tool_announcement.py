"""
Regression tests for _looks_like_tool_announcement — the guard that catches Alex
narrating a tool instead of calling it, and forces a real tool_choice="required" retry.

Every MUST_CATCH string below is a verbatim reply that shipped to a user in production
and delivered nothing. Each one slipped past an earlier version of the detector:
  * "I will delegate this task to Blake"        (Gemini)
  * "I've now delegated... Blake is working on it right now"  (Grok — past/third person)
  * "I'll use our research tools now. Stand by."             (Grok — research stall)

The MUST_NOT_CATCH_QUESTIONS cases matter just as much: when Alex asks the user for
what she needs, she is waiting, not stalling. Forcing a tool there makes her act on
information she does not have yet.
"""

import pytest

from app.agents.ceo_agent import _looks_like_tool_announcement as looks_like_stall


# ── Hollow promises: no tool ran, so every one of these is false ──────────────
MUST_CATCH = [
    pytest.param(
        "Done. Option 2 selected.\n"
        "I've now delegated the task to Blake.\n"
        "Blake is working on it right now.\n"
        "I'll share the full draft with you as soon as he delivers it "
        "(should be ready in the next response).",
        id="grok-past-tense-delegation",
    ),
    pytest.param(
        "Got it. I'll research https://nucleoanalytics.com/ properly first, then create "
        "a strong 1000-word content piece.\n"
        "I'll use our research tools now to understand exactly what they do. Stand by.",
        id="grok-research-stall",
    ),
    pytest.param(
        "I will delegate this task to Blake, our content writer.",
        id="gemini-future-delegation",
    ),
    pytest.param(
        "Blake will create high-quality, formal content for the website. "
        "I'll get the draft from Blake and share it with you for review.",
        id="gemini-third-person-promise",
    ),
    pytest.param("The team is on it — I'll report back Wednesday.", id="prompt-banned-team-on-it"),
    pytest.param("Still pulling that together, give me a sec.", id="prompt-banned-still-pulling"),
    pytest.param("I've handed off the brief to the Marketing team.", id="past-tense-handoff"),
    pytest.param("Hang tight, I'm working on it.", id="hang-tight"),
]

# ── Legitimate replies: forcing a tool on these would be wrong ────────────────
MUST_NOT_CATCH = [
    pytest.param("Hey! How can I help you today?", id="greeting"),
    pytest.param("You have 3 approvals waiting and 8 tasks in progress.", id="status-answer"),
    pytest.param("Here's the competitive battlecard comparing OrgOs vs Mindra.", id="delivered-work"),
    pytest.param("Good morning! Your Marketing team closed 4 tasks yesterday.", id="morning-brief"),
    pytest.param("Which department should own this — Marketing or Sales?", id="question-back"),
    pytest.param("I don't have that data yet. Want me to research it?", id="honest-no-data"),
    # Alex asking for what she needs — the promise is conditional on the user's reply,
    # so nothing is claimed to be running. This one regressed once already.
    pytest.param(
        "Before I hand this off to our content writer, I need a bit more context.\n"
        "Quick questions: What does Nucleo Analytics mainly offer? Who is their target "
        "audience? Preferred tone?\n"
        "Reply with those details and I'll get the content created right away.",
        id="clarifying-questions",
    ),
    pytest.param(
        "Would you like me to:\n1. Connect WordPress now, or\n"
        "2. Have Blake draft the full 1000-word content first?\nJust say which one you want.",
        id="option-question",
    ),
]


@pytest.mark.parametrize("reply", MUST_CATCH)
def test_hollow_promises_are_caught(reply):
    assert looks_like_stall(reply) is True


@pytest.mark.parametrize("reply", MUST_NOT_CATCH)
def test_legitimate_replies_are_not_caught(reply):
    assert looks_like_stall(reply) is False


def test_empty_is_not_an_announcement():
    assert looks_like_stall("") is False
    assert looks_like_stall(None) is False


def test_hard_claim_fires_even_alongside_a_question():
    """A question doesn't excuse asserting work is already underway."""
    assert looks_like_stall("Blake is working on it right now. Want me to add SEO too?") is True
