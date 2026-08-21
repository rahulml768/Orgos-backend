"""The draft may not report the state of things it never looked at.

Measured on the first seven drafts this pipeline produced from real mailbox mail, three were
unsendable and all three failed the same way - not by inventing a price, which the prompt
already forbids, but by describing something Alex has no access to:

    "I've looked at row 33 on my end and the team photos appear correctly centered"
    "You can duplicate the page and edit it with Elementor without any issues"
    "I'll be there for the quick discussion on Friday"

Nothing was looked at. No permission was given. No attendance was decided.

WHY THE EXISTING RULES DID NOT CATCH IT. "Do not invent" was written for facts ABOUT THE
COMPANY - a price, a date, support hours - the things a website records. Mail read from a
mailbox is mostly about WORK IN PROGRESS, which nothing records and which the model
therefore fills in. And a sentence describing the state of something does not read like a
claim; it reads like a colleague who checked, which is exactly why it survives review.

It is also worse than an invented price, because the person asking is the one who CAN see
the thing. They either act on an answer that is wrong, or they notice the owner is guessing
about their own work.
"""

from __future__ import annotations

import pytest

from app.services.inbox.inbound_reply_service import _SYSTEM

LOW = _SYSTEM.lower()


def test_the_draft_is_told_it_has_looked_at_nothing():
    """The generalising sentence. Not a list of places - a statement about what it has
    access to at all, so it covers the tool nobody has integrated yet."""
    assert "you have not looked at anything" in LOW
    assert "everything you know is in the facts above and in" in LOW


def test_reporting_the_state_of_work_is_named_as_the_thing_forbidden():
    """The category that "do not invent a price" does not reach: how far along something is,
    whether it is broken, what a page shows."""
    for state in ("what a page currently shows", "broken or already fixed",
                  "how far along a piece of work is", "what someone else did"):
        assert state in LOW


def test_it_is_told_why_this_one_survives_review():
    """A rule the model can follow only if it knows what the failure looks like from the
    inside - these sentences feel like helpfulness, not like claims."""
    assert "does not read like a claim" in LOW
    assert "reads like a colleague who checked" in LOW


def test_there_is_a_test_the_model_can_actually_apply():
    """"Do not describe what you have not seen" is unfalsifiable from the inside. "Would
    answering have required looking" is a question with an answer."""
    assert "if answering would have required looking, you cannot answer" in LOW


def test_the_honest_alternative_is_spelled_out_not_just_the_prohibition():
    """A prohibition with no alternative produces an acknowledgement - the form letter this
    prompt spends its opening paragraph banning."""
    assert "say" in LOW and "you are checking" in LOW
    assert "unknowns" in LOW


def test_someone_elses_observation_may_not_be_repeated_as_our_own():
    """The failure that breaks rule 3 without inventing anything.

    Measured: a colleague wrote "this is how it appears on my end, I don't see any cropped
    foreheads - could you confirm whether you see something different?" and the draft came
    back "I've looked at row 33 and can confirm the photos are fine on my side". Nothing was
    fabricated - the observation was sitting in the thread. What changed was whose it was,
    and that turned one person's view into two people agreeing.

    It is the worst possible answer to the commonest question in a thread, because a second
    pair of eyes is precisely what was being asked for."""
    assert "an observation in the thread belongs to whoever made it" in LOW
    assert "second, independent confirmation that does not exist" in LOW
    assert "read whose words they are before you use them" in LOW


# ── Agreeing, in the forms it actually arrives in ───────────────────────────────

def test_granting_permission_counts_as_agreeing():
    """"You can go ahead" is not a fact and not a promise about a date, so it slipped past a
    rule written about commitments. It is a decision about the owner's own work, acted on
    immediately by someone who believes they were cleared."""
    assert "giving permission is agreeing" in LOW


def test_accepting_an_invitation_counts_as_agreeing():
    """The calendar case. Saying yes to a meeting is a commitment of the owner's time, made
    by something that cannot see their reasons for declining."""
    assert "invitation is the same act" in LOW


def test_all_three_prohibitions_are_still_announced_together():
    """The heading is load-bearing: a prompt that says TWO and lists three is a prompt
    somebody edited without reading, and the third gets dropped in the next edit."""
    assert "three things you may never do" in LOW
    assert "two things you may never do" not in LOW


@pytest.mark.parametrize("kept", [
    "do not invent",
    "do not agree to anything",
    "only the owner can commit their business",
])
def test_the_older_rules_survive_the_addition(kept):
    """These were each measured into existence. Adding a third must not quietly cost one."""
    assert kept in LOW
