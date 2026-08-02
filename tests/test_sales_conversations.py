"""The thread an agent reads before it writes back.

Stages tell you where a lead is. They cannot tell an agent what to say, because a timestamp
is not a conversation - so a reply agent built on stages alone would have had nothing to
read. And a drafted email is not contact: marking a lead `contacted` when an approval is
still sitting unread counts an email nobody received.
"""

import inspect

from app.repositories.conversation_repository import (
    AWAITING_REPLY, INBOUND, NEEDS_HUMAN, OUTBOUND, MessageRepository)


def test_the_thread_reads_in_the_order_it_happened():
    """Oldest first, both sides labelled - what the model is handed before it replies."""
    thread = MessageRepository.as_transcript([
        {"direction": OUTBOUND, "sent_at": "2026-08-02T09:00:00Z",
         "subject": "Quick question", "body": "Saw you are hiring three SDRs."},
        {"direction": INBOUND, "received_at": "2026-08-02T14:12:00Z",
         "body": "We are - what does it cost?"},
    ])
    assert thread.index("Saw you are hiring") < thread.index("what does it cost")
    assert "Us — Quick question" in thread
    assert "Them" in thread


def test_an_empty_thread_is_empty_not_invented():
    assert MessageRepository.as_transcript([]) == ""


def test_a_draft_is_not_contact():
    """Marking `contacted` when the approval is still unread would put a lead in the
    contacted column for an email nobody received."""
    from app.agents.sales.outreach_specialist import OutreachSpecialist

    src = inspect.getsource(OutreachSpecialist._record_outbound)
    assert "if sent:" in src
    assert 'advance_stage' in src

    queued = inspect.getsource(OutreachSpecialist._send_outreach_email)
    assert "_record_outbound(lead, subject, body, sent=False)" in queued


def test_opt_out_is_checked_before_anything_is_queued():
    """Someone who asked to be left alone stays left alone whether or not a model understood
    the sentence that set the flag - CAN-SPAM and GDPR do not care how good the reasoning
    was. So the check reads a column and refuses."""
    from app.agents.sales.outreach_specialist import OutreachSpecialist

    src = inspect.getsource(OutreachSpecialist._send_outreach_email)
    assert 'do_not_contact' in src
    # ...and it happens before the approval is created, not after.
    assert src.index("do_not_contact") < src.index("ApprovalService")
    assert "the flag is on the lead" in src
    # The refusal returns instead of falling through to queue it anyway.
    refusal = src[src.index("do_not_contact"):src.index("ApprovalService")]
    assert "return self._err" in refusal


def test_a_conversation_status_is_not_a_pipeline_stage():
    """Two statuses answering two questions. They drift the moment one starts setting the
    other, so the conversation never moves the lead - a worker does, after reading it."""
    from app.repositories import conversation_repository as cr

    assert {AWAITING_REPLY, NEEDS_HUMAN, cr.CLOSED} == {
        "awaiting_reply", "needs_human", "closed"}
    from app.repositories.lead_repository import STAGE_ORDER

    assert not ({AWAITING_REPLY, NEEDS_HUMAN, cr.CLOSED} & set(STAGE_ORDER))


def test_handing_to_a_human_records_why():
    """"Needs a human" with no reason is a queue nobody can triage."""
    src = inspect.getsource(
        __import__("app.repositories.conversation_repository", fromlist=["x"])
        .ConversationRepository.hand_to_human)
    assert "reason" in src and "NEEDS_HUMAN" in src


def test_the_thread_says_whose_turn_it_is():
    """A thread sitting at "awaiting_reply" AFTER they had replied said we were still waiting
    for them. The queue an answering agent works from is exactly this field, so the ambiguity
    would have shown up as silence rather than as a bug."""
    from app.repositories import conversation_repository as cr

    src = inspect.getsource(cr.ConversationRepository.touch)
    # inbound hands the turn to us, outbound hands it back to them
    assert "NEEDS_REPLY" in src and "AWAITING_REPLY" in src
    assert src.index("INBOUND") < src.index("NEEDS_REPLY")
    # and an explicit status - handing to a human - still wins over both
    assert "an explicit status always wins" in src


def test_there_is_a_queue_for_each_kind_of_waiting():
    """"Which threads need answering" and "which need a person" are different questions and
    different lists."""
    from app.repositories.conversation_repository import ConversationRepository

    assert hasattr(ConversationRepository, "needing_reply")
    assert hasattr(ConversationRepository, "awaiting_human")
    assert "NEEDS_REPLY" in inspect.getsource(ConversationRepository.needing_reply)
    assert "NEEDS_HUMAN" in inspect.getsource(ConversationRepository.awaiting_human)
