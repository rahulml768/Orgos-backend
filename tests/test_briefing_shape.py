"""The morning briefing's shape, and the two instructions that were fighting each other.

The delivery layer reads headings: the founder's email builds its layout from them, the
subject line counts what needs them from them, and the app groups by them. The briefing
prompt said, in these words, "Plain text - no headers, 4-6 short lines".

The model obeyed. Every briefing arrived as one paragraph, parsed into a single untitled
block, counted zero actions, and was mailed with the subject "nothing needs you" over a body
naming two waiting approvals. Nothing was broken and nothing errored - two halves of the
system simply disagreed about what a briefing is, and the half that lost was the one the
founder reads.

These tests hold both ends of that agreement at once.
"""

from __future__ import annotations

import pytest

from app.services.social import digest_format as d
from app.services.company.briefing_service import BriefingService

SYSTEM = BriefingService._BRIEFING_SYSTEM
LOW = SYSTEM.lower()


# ── The two halves have to agree ────────────────────────────────────────────────

def test_the_prompt_no_longer_forbids_headings():
    """The line that caused it, checked as the INSTRUCTION rather than as the words.

    The prompt still quotes its own history - "this used to say 'no headers, 4-6 short
    lines'" - and that sentence is worth keeping: it is why the next person tidying the
    voice section will not delete the headings again. So the test looks for the directive,
    not the phrase, which is the difference between pinning a decision and pinning a
    spelling."""
    assert "plain text - no headers" not in LOW
    assert "voice: warm, direct, senior. 4-6 short lines" not in LOW
    # The surviving mention is the explanation of what went wrong, and it is quoted.
    assert "used to say 'no headers" in LOW


def test_the_prompt_requires_labelled_parts():
    assert "write it in labelled parts" in LOW
    assert "degrades to a false one" in LOW


def test_the_prompt_names_the_exact_marker_the_parser_reads():
    """First attempt after requiring headings, the model wrote `Today -` and the parser saw
    nothing: it matches on the asterisks. An instruction to "use headings" is not the same
    instruction as "use THIS heading syntax"."""
    assert "wrapped in asterisks" in LOW
    assert "*needs you*" in LOW


@pytest.mark.parametrize("heading", ["Today", "Needs you", "At risk", "Next"])
def test_every_heading_the_prompt_asks_for_is_one_the_parser_understands(heading):
    """The contract, checked from the parser's side. A heading the prompt invents and the
    parser cannot read would silently drop that whole section's styling - and, for the
    action tones, its contribution to the subject line."""
    sections = d.parse(f"*{heading}*\n- something\n")
    assert len(sections) == 1
    assert sections[0]["title"] == heading
    assert not d.is_unstructured(sections)


def test_the_parts_that_need_the_founder_are_counted():
    """"Needs you" and "At risk" are the tones the subject counts. If the prompt renamed
    them, the count would go to zero and the subject would say nothing needs them."""
    sections = d.parse("*Needs you*\n- Approve the ad test.\n*At risk*\n- A goal is stalling.\n")
    assert d.action_count(sections) == 2
    # Counting moved out of the subject and into the tail: what leads is the ask itself.
    subject = d.subject_for("X", sections)
    assert "+1 more" in subject and subject.startswith("X - ")


def test_a_briefing_with_only_reporting_parts_counts_nothing():
    """The quiet morning still has to be able to say so."""
    sections = d.parse("*Next*\n- I'll draft the brief.\n")
    assert d.action_count(sections) == 0


# ── Empty headings are worse than missing ones ──────────────────────────────────

def test_the_prompt_says_to_skip_parts_with_nothing_in_them():
    """A heading over nothing teaches the founder the structure is decoration, and from the
    third day the whole thing is skimmed."""
    assert "skip any part you have nothing real for" in LOW
    assert "empty heading is worse than no heading" in LOW


# ── Who it is written to, and what it may promise ───────────────────────────────

def test_it_is_addressed_to_the_founder():
    assert "you are writing to them, not about them" in LOW


def test_the_closing_line_may_not_be_a_promise_to_get_in_touch():
    """Measured twice: briefings ended "I'll send you a quick Slack reminder to share the
    competitor list" and "I'll send you the list of pending approvals". Both name a step
    already finished by the time it is read - the briefing IS Alex getting in touch - and
    they land as an assistant promising to do the thing it has just done."""
    assert "it cannot be telling them something" in LOW
    assert "already finished by the time they read it" in LOW
    # And it offers the honest alternative, or the model has nothing to write instead.
    assert "everything waits on them" in LOW


def test_plain_words_are_required_with_a_test_that_can_be_applied():
    assert "plain words" in LOW
    assert "another company's briefing unedited" in LOW


# ── Room to actually write it ───────────────────────────────────────────────────

def test_there_is_budget_for_the_parts_it_asks_for():
    """At 450 tokens a briefing that opens with a schedule and three headings runs out
    mid-list - and the part it loses is the last one, which is where "what needs you" sits
    when the schedule is long."""
    import inspect

    src = inspect.getsource(BriefingService._llm_briefing)
    assert "max_tokens=900" in src
