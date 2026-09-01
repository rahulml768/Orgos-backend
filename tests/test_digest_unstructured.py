"""What the subject line may claim when the digest came back as prose.

The email's layout, the subject's count and the app's grouping are all derived from the
digest's headings. The prompt asks for them; nothing enforced it. Measured on real
deliveries: four of five daily digests arrived as paragraphs, parsed into one untitled
block, counted as zero actions, and were mailed with the subject "nothing needs you" - over
a body whose own opening line named two waiting approvals.

That is the failure this file exists to stop, and it is not a formatting complaint. The
subject is the half a founder reads on a phone without opening anything, and it was
FALSE - not vague, not unhelpful. Prose did not degrade the digest to a plainer one; it
degraded it to a lie.

Not knowing and knowing there is nothing are different states, and only one of them is safe
to announce.
"""

from __future__ import annotations

import pytest

from app.services.social import digest_format as d

STRUCTURED = ("• *Needs you*\n- Approve the ad test.\n- Confirm the salary band.\n"
              "• *Did*\n- Updated a goal.\n")
QUIET = "• *Did*\n- Updated a goal.\n"
PROSE = ("The biggest immediate risk is the competitor research request still pending.\n\n"
         "We have two approvals waiting, but they are lower priority.\n")


# ── Telling the two states apart ────────────────────────────────────────────────

def test_prose_is_recognised_as_having_no_shape():
    assert d.is_unstructured(d.parse(PROSE)) is True


def test_a_labelled_digest_is_not():
    assert d.is_unstructured(d.parse(STRUCTURED)) is False
    assert d.is_unstructured(d.parse(QUIET)) is False


def test_an_empty_digest_counts_as_unstructured():
    """Nothing to read is not the same as having read it and found nothing."""
    assert d.is_unstructured(d.parse("")) is True


# ── What the subject is allowed to say ──────────────────────────────────────────

def test_an_unstructured_digest_makes_no_claim_at_all():
    """The fix. Silence about the count is honest; "nothing needs you" is not, because
    nobody looked - the headings that would have been counted never arrived."""
    assert d.subject_for("Northwind - morning briefing", d.parse(PROSE)) == \
        "Northwind - morning briefing"


def test_a_real_quiet_day_still_says_so():
    """The valuable half of this feature, and it must survive the fix: a morning that needs
    nothing saying so from the outside is what stops every digest looking equally urgent."""
    assert d.subject_for("X", d.parse(QUIET)).endswith("nothing needs you")


def test_a_digest_that_needs_things_still_counts_them():
    # The count moved out of the badge and into the tail - the subject now leads with the
    # first ask by name, and says how many others are waiting behind it.
    subject = d.subject_for("X", d.parse(STRUCTURED))
    assert "+1 more" in subject and not subject.endswith("nothing needs you")


def test_the_measured_failure_no_longer_reproduces():
    """The exact body that shipped: prose naming two waiting approvals, mailed as "nothing
    needs you"."""
    subject = d.subject_for("Zavorik AI - your proactive check-in", d.parse(PROSE))
    assert "nothing needs you" not in subject
    assert "two approvals" not in subject          # and it does not guess the other way


# ── The prompt that should stop it arising ──────────────────────────────────────

def test_the_prompt_says_the_labels_are_required():
    from app.services.company.proactive_service import _REVIEW_PROMPT

    low = _REVIEW_PROMPT.lower()
    assert "the labels are not optional" in low
    # And says WHY, in terms of what breaks - an instruction with no consequence attached
    # is the one that gets dropped when the model is optimising for prose.
    assert "prose does not degrade to a plainer digest" in low


def test_the_prompt_fixes_who_is_being_addressed():
    """Measured: a digest delivered TO the founder ended "send a quick Slack to the founder
    asking for those competitor URLs" - written to a colleague, addressed to the subject."""
    from app.services.company.proactive_service import _REVIEW_PROMPT

    low = _REVIEW_PROMPT.lower()
    assert "you are writing to the founder, not about them" in low
    assert "second person" in low


def test_the_prompt_bans_vocabulary_that_fits_any_company():
    """The test for tone that can actually be applied: would this sentence survive being
    pasted into another company's briefing?"""
    from app.services.company.proactive_service import _REVIEW_PROMPT

    low = _REVIEW_PROMPT.lower()
    assert "plain words" in low
    assert "another company's briefing unedited" in low
