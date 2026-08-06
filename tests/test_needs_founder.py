"""When only the founder knows, Alex asks the founder.

The failure this fixes, seen end to end in a real session: asked to email a partner about
tomorrow's meeting, Alex handed the job to the email specialist. The specialist did the
right thing and asked "who is the partner, when is the meeting, what's the agenda". Alex
answered "Use your professional judgement." The specialist, told to decide, produced an
email addressed to [Partner Name] about a meeting on [Date] at [Time], signed [Your Name].

Nobody lied and nothing crashed. It was still useless: the founder waited for a draft and
got a form, with every fact they would have supplied in one sentence still missing.

Two things went wrong and both are covered here - Alex treating an unanswerable question as
a judgement call, and nothing downstream noticing that the result was full of holes.
"""

import re

import pytest

from app.agents.ceo_agent import CeoAgent, NEEDS_FOUNDER


# ── Telling the two kinds of question apart ──────────────────────────────────

def test_alex_is_told_to_distinguish_facts_from_judgement():
    """The prompt is the fix: without naming both kinds, "be decisive" reads as "decide
    everything", including things Alex cannot possibly know."""
    import inspect
    src = inspect.getsource(CeoAgent._make_alex_reply_fn)

    assert "JUDGEMENT question" in src
    assert "FACT question" in src
    assert NEEDS_FOUNDER in src
    # And it must say what going wrong looks like, not just what to do.
    assert "[Partner Name]" in src


def test_a_specialist_told_to_stop_is_told_not_to_leave_blanks():
    """Stopping is not enough on its own - a specialist that stops and still emits a
    skeleton has produced the same form, just faster."""
    import inspect
    from app.agents.base import EmployeeAgent
    src = inspect.getsource(EmployeeAgent._clarify)

    assert NEEDS_FOUNDER in src
    assert "do NOT write the deliverable" in src
    assert "[Name]" in src and "[Date]" in src
    # It has to ask for the missing thing in a form the founder can answer quickly.
    assert "answer in a sentence" in src


def test_the_unsupervised_answer_is_a_marker_not_a_phrase():
    """A specialist has to BRANCH on this. Recognising "I don't know, ask the founder" in
    free text would mean matching phrasings, and the phrasing is the model's to choose."""
    assert NEEDS_FOUNDER.isupper()
    assert " " not in NEEDS_FOUNDER


# ── Unfilled slots, detected by shape ────────────────────────────────────────

@pytest.fixture
def agent():
    return CeoAgent.__new__(CeoAgent)


@pytest.mark.parametrize("body", [
    "Hi [Partner Name], confirming our meeting on [Date].",
    "Hi <Your Name>",
    "Hello {{first_name}}",
    "Best regards,\n[Your Title]",
])
def test_an_unfilled_slot_stops_the_send(agent, body):
    assert agent._has_placeholder_data({"to": "dana@northwind.com", "body": body}) is True


@pytest.mark.parametrize("body", [
    "Please review (see the attached deck) before Friday.",
    "As noted [1], revenue rose 12% last quarter.",
    "My todo list is attached - nothing urgent.",
    "Hi Dana, confirming 3pm tomorrow. Agenda: pricing, then timelines.",
])
def test_ordinary_prose_is_not_mistaken_for_a_slot(agent, body):
    """The cost of being wrong here is a refusal to send a perfectly good email, so the
    shape has to be narrow: a citation, a parenthesis, the word 'todo' in a sentence."""
    assert agent._has_placeholder_data({"to": "dana@northwind.com", "body": body}) is False


def test_an_undeliverable_address_stops_the_send(agent):
    """RFC 2606 reserves these for examples, so nobody receives at one."""
    assert agent._has_placeholder_data({"to": "someone@example.com", "body": "Hi"}) is True


def test_detection_is_by_shape_not_by_a_word_list():
    """The list this replaced held two dozen strings and was wrong in both directions
    forever: it missed [Partner Name] and [Date] - exactly what shipped - while flagging
    any real message containing "todo" or "xxx"."""
    import inspect
    src = inspect.getsource(CeoAgent._has_placeholder_data)

    # No vocabulary in the matcher itself.
    assert "placeholder_indicators" not in src
    for word in ("tbd", "dummy", "todo", "fill in"):
        assert word not in src.lower(), f"word list crept back in: {word}"
    # It is a regex over structure.
    assert isinstance(CeoAgent._SLOT_RE, re.Pattern)
