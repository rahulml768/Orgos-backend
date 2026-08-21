"""The stall guard: a turn that PROMISED work instead of doing it.

WHAT THIS USED TO TEST, and why it no longer can. The guard was 93 phrases matched against
the reply - "I've now delegated the task to Blake", "Blake is working on it right now",
"I'll use our research tools now. Stand by." Each of those shipped to a real user and
delivered nothing, and each one slipped past an earlier version of the list, because the
list was matching the model's WORDING and the model picks new wording every day.

The question is now asked of the MESSAGE instead, before any wording exists: the router
already judges whether an honest answer needs a tool, and `actions` is a fact about whether
one ran. So the strings above are no longer inputs to anything - they are history, kept here
because they are the reason the mechanism changed.

What is tested instead is the rule itself, which is smaller and holds in every language.
"""

import pytest

from app.agents.ceo.turn_steering import is_a_stall


class _Route:
    def __init__(self, needs_tools: bool):
        self.needs_tools = needs_tools


def test_needed_a_tool_and_none_ran_is_a_stall():
    """The whole rule. Whatever the reply says, nothing was done."""
    assert is_a_stall(_Route(True), has_text=True, actions_ran=False, already_retried=False)


def test_a_tool_ran_so_nothing_was_promised():
    assert not is_a_stall(_Route(True), has_text=True, actions_ran=True, already_retried=False)


def test_no_tool_was_needed_so_prose_is_the_answer():
    """Advice, an explanation, a greeting - text IS the deliverable here."""
    assert not is_a_stall(_Route(False), has_text=True, actions_ran=False, already_retried=False)


def test_a_question_back_is_not_a_stall():
    """Alex asking the founder for what she needs is waiting, not stalling.

    The old detector needed a second list of phrases to excuse this case, because the
    reply's wording looked identical to a promise. Here it falls out for free: the router
    marks a turn that only needs an answer from the founder as needing no tool.
    """
    assert not is_a_stall(_Route(False), has_text=True, actions_ran=False, already_retried=False)


def test_only_one_retry():
    """The forced retry happens once. A second would loop on a model that will not call."""
    assert not is_a_stall(_Route(True), has_text=True, actions_ran=False, already_retried=True)


def test_no_text_no_stall():
    """Nothing was said, so nothing was promised - the tool-call path handles this turn."""
    assert not is_a_stall(_Route(True), has_text=False, actions_ran=False, already_retried=False)


@pytest.mark.parametrize("shipped_reply", [
    "I've now delegated the task to Blake. Blake is working on it right now.",
    "I'll use our research tools now. Stand by.",
    "I will delegate this task to Blake",
])
def test_the_replies_that_shipped_are_caught_by_the_facts_not_the_words(shipped_reply):
    """Each of these went to a real user and delivered nothing.

    None of them is read any more. What catches them now is that the message they answered
    needed a tool and no tool ran - true of all three, and true of the next phrasing nobody
    has thought of yet.
    """
    assert is_a_stall(_Route(True), has_text=bool(shipped_reply),
                      actions_ran=False, already_retried=False)
