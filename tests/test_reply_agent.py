"""Replying to a real person, with two guards that fail differently.

The model is asked to hand anything commercial or angry to a human. That is an instruction,
and instructions have failed in this codebase more than once. So whatever it produces is
then checked for commercial specifics nothing in the thread supports - and a draft that
invented one is handed over regardless of what the model concluded. The judgement can be
wrong; the consequence that matters cannot ship.
"""

import inspect

from app.agents.marketing.content_base import ContentBaseAgent
from app.agents.sales.outreach_specialist import OutreachSpecialist

THREAD = """[2026-08-02] Us — Quick question
Saw you are hiring three SDRs. We help teams like yours book more meetings.

[2026-08-02] Them
Interested. What does it cost?"""


def test_a_priced_reply_is_caught_even_if_the_model_did_not_hand_over():
    """The structural half. A reply stating a price the thread does not support is a
    commitment we invented - the same class as the proposal that priced itself at $2,500/mo
    from nothing."""
    answered_anyway = ("Happy to help. Our Growth plan is $1,499/mo on a 12-month term, "
                       "with a 30-day money-back guarantee.")
    found = ContentBaseAgent.unconfirmed_claims(answered_anyway, THREAD)
    assert any("1,499" in c for c in found)
    assert any("12-month" in c for c in found)

    src = inspect.getsource(OutreachSpecialist._write_followup_reply)
    # the check runs on the draft, and turns into a handoff without asking the model again
    assert "unconfirmed_claims" in src
    assert "if invented and not handoff:" in src


def test_a_reply_that_declines_to_invent_passes():
    """The guard must not fire on the right answer, or it is noise and gets ignored."""
    honest = ("Good question - pricing depends on volume, so let me get you the right "
              "number rather than guess. Free for a 15-minute call this week?")
    assert ContentBaseAgent.unconfirmed_claims(honest, THREAD) == []


def _prompt_text(fn) -> str:
    """The source with adjacent string literals joined - i.e. what the model is handed.

    Asserting on raw source finds phrases only where they happen not to wrap, which tests
    the formatter rather than the instruction.
    """
    import re

    return re.sub(r'"\s+"', "", inspect.getsource(fn))


def test_the_model_is_told_what_it_may_not_answer():
    """The other half. It can fail, which is why it is not the only guard."""
    prompt = _prompt_text(OutreachSpecialist._write_followup_reply)
    for topic in ("price or contract terms", "anything legal", "complaint or real anger",
                  "request to stop contacting them"):
        assert topic in prompt, topic
    assert "handoff_reason" in prompt
    # ...and it is told WHY, not just what - an instruction with a reason survives rewording
    assert "honour or retract" in prompt


def test_handing_over_withholds_the_draft_and_says_why():
    """A handoff that still shows a draft invites someone to send it."""
    src = inspect.getsource(OutreachSpecialist._write_followup_reply)
    handoff = src[src.index("if handoff:"):]
    assert '"status": "handed to a human"' in handoff
    assert '"draft_withheld"' in handoff
    assert "Do not offer to send anything" in _prompt_text(
        OutreachSpecialist._write_followup_reply)
    assert "_hand_conversation_to_human" in handoff


def test_the_reply_is_written_from_the_stored_thread():
    """A reply written from a pasted fragment answers whatever the founder happened to copy,
    and misses what we already promised this person three messages ago."""
    src = inspect.getsource(OutreachSpecialist._thread_for)
    assert "as_transcript" in src
    assert "direction" in src and "INBOUND" in src

    tool = inspect.getsource(OutreachSpecialist._write_followup_reply)
    assert "lead_id" in tool and "_thread_for" in tool


def test_a_lead_who_opted_out_gets_no_draft_at_all():
    """Not even a draft. A reply drafted for someone who asked to be left alone is one
    approval click away from being sent to them."""
    src = inspect.getsource(OutreachSpecialist._write_followup_reply)
    assert "do_not_contact" in src
    assert src.index("do_not_contact") < src.index("_llm_json_ctx")


def test_nothing_is_ever_sent_from_here():
    """Every reply is a draft. The send path is a separate tool with its own approval."""
    src = inspect.getsource(OutreachSpecialist._write_followup_reply)
    assert "DRAFT - needs human approval before send" in src
    assert "nothing has been sent" in src
    for forbidden in ("smtp", "send_email(", "provider.send"):
        assert forbidden not in src
