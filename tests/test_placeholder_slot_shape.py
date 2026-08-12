"""An unfilled slot is text a person was meant to replace - markup is not.

`<br>` inside a markdown table matched the slot pattern and flagged a finished, fully
researched memo as leaking placeholders. Angle brackets have a second, legitimate meaning
that square brackets do not, so they carry one extra condition: a slot reads like text (it
has a space or a capital), a tag does not.
"""

from __future__ import annotations

import pytest

from app.agents.ceo_agent import CeoAgent

SLOT = CeoAgent._SLOT_RE


@pytest.mark.parametrize("text", [
    "Row one<br>Row two",          # the measured false alarm
    "x <br> y",
    "<strong>bold</strong>",
    "<em>note</em>",
    "<td>1</td>",
    "<hr>",
    "see [1] and [2]",             # citations
    "(see the attached deck)",
])
def test_markup_and_prose_are_not_slots(text):
    assert SLOT.search(text) is None


@pytest.mark.parametrize("text", [
    "Hi [Partner Name],",
    "due [Date]",
    "Hi <Partner Name>,",
    "<Your Title>",
    "{{date}}",
    "[client name]",
    "[email]",
])
def test_real_slots_are_still_caught(text):
    assert SLOT.search(text) is not None


def test_the_reply_check_agrees_with_the_pattern():
    """The email/action guard and the reply anomaly flag share this pattern - a memo full
    of <br> must pass both, and a draft addressed to [Partner Name] must fail both."""
    agent = CeoAgent.__new__(CeoAgent)
    assert agent._has_placeholder_data({"body": "Q1<br>Q2 grew 4%"}) is False
    assert agent._has_placeholder_data({"body": "Hi [Partner Name], see attached"}) is True
