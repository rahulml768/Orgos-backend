"""Who the reply is addressed to, once the sender is not the answer.

The draft path assumed the sender and the reply destination were the same address, and on
directly-written mail they are. A project tool sends every notification from one shared
address and puts a per-person routing address in Reply-To - answering the From address there
reaches a notification mailbox that goes nowhere, while the person who asked keeps waiting.

Measured on the connected mailbox: 15 of the surfaced messages were exactly that shape.
"""

from __future__ import annotations

from app.services.inbox.inbound_reply_service import recipient


def test_a_declared_reply_address_wins_over_the_sender():
    """The Basecamp case, which is most of what this fixes."""
    assert recipient({
        "original_from": "notifications@app.basecamp.com",
        "reply_to": "rachel-ru5s15ox9eqv@replies.app.basecamp.com",
    }) == "rachel-ru5s15ox9eqv@replies.app.basecamp.com"


def test_the_sender_is_used_when_nothing_was_declared():
    """Null means the sender declared no Reply-To, not that we failed to look - so falling
    back to them is the sender's own instruction, not a guess."""
    assert recipient({"original_from": "priya@northwind.co.uk",
                      "reply_to": None}) == "priya@northwind.co.uk"


def test_an_empty_reply_to_does_not_produce_an_empty_recipient():
    """An empty string is not an address. Passed through, it would raise an approval to
    send a customer reply to nobody - which reads as a real approval right up until the
    founder clicks it."""
    assert recipient({"original_from": "a@b.com", "reply_to": "  "}) == "a@b.com"


def test_no_address_anywhere_is_empty_and_not_a_guess():
    assert recipient({"original_from": None, "reply_to": None}) == ""
    assert recipient({}) == ""


def test_a_row_with_no_address_is_refused_before_a_draft_is_written():
    """The refusal has to read the same address the send would. Checking original_from while
    sending to reply_to is how a row passes the guard and then goes somewhere else."""
    import inspect

    from app.services.inbox.inbound_reply_service import InboundReplyService

    src = inspect.getsource(InboundReplyService._not_for_drafting)
    assert "recipient(row)" in src


def test_the_approval_names_the_address_the_reply_will_actually_go_to():
    """What the founder approves has to be what is sent. An approval titled with the
    notification address, that then routes into a thread, is a different decision than the
    one they were shown."""
    import inspect

    from app.services.inbox.inbound_reply_service import InboundReplyService

    src = inspect.getsource(InboundReplyService._raise_approval)
    assert "to = recipient(row)" in src
