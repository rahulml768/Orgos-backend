"""Where a reply goes, when that is not who sent it.

`original_from` answers "who wrote this". The reply path treated it as also answering
"where does an answer go", and on directly-written mail those are the same address so
nothing noticed. A project tool sends every notification from one shared address and puts a
per-person one in Reply-To:

    From:     "Yash Madaan (Basecamp)" <notifications@app.basecamp.com>
    Reply-To: yash-madaan-Sez3Z8MGEfz1@replies.app.basecamp.com

Measured on the connected mailbox: 15 of the 18 surfaced messages that looked like robot
mail carry one. Reading only From would have answered a notification address that goes
nowhere while somebody waited - and the founder would have been asked to approve it.

THIS COLUMN IS ROUTING, NOT IDENTITY, and the tests below pin that as hard as they pin the
parsing. A per-person reply address looks like an identity and is not one: the mailbox gets
these because its owner is a MEMBER of the project, so the far end is as likely to be a
colleague or a contractor as a customer. Reading it as identity is how a pipeline ends up
telling a founder that their own teammate is a client asking about pricing.
"""

from __future__ import annotations

from app.services.inbox.gmail_inbox_sync import GmailInboxSync

SYNC = GmailInboxSync()


def payload(*headers):
    return {"headers": [{"name": n, "value": v} for n, v in headers]}


# ── Reading the header ──────────────────────────────────────────────────────────

def test_a_per_person_reply_address_is_recorded():
    """The Basecamp case, which is most of the volume this fixes."""
    p = payload(("Reply-To", "yash-madaan-Sez3Z8MGEfz1@replies.app.basecamp.com"))
    assert (SYNC._reply_to(p, "notifications@app.basecamp.com")
            == "yash-madaan-sez3z8mgefz1@replies.app.basecamp.com")


def test_no_reply_to_header_is_null_not_a_copy_of_the_sender():
    """Null means the sender declared nothing, so a reply goes to whoever sent it. Copying
    original_from here would put the same value in two places that can drift apart, and buy
    nothing that could ever be read."""
    assert SYNC._reply_to(payload(("From", "priya@northwind.co.uk")),
                          "priya@northwind.co.uk") is None


def test_a_reply_to_that_merely_repeats_the_sender_is_null():
    """Plenty of senders set Reply-To to themselves. That is not the case this column
    exists for, and storing it would make "this differs from the sender" unanswerable."""
    assert SYNC._reply_to(payload(("Reply-To", "Priya <priya@northwind.co.uk>")),
                          "priya@northwind.co.uk") is None


def test_the_header_name_is_matched_whatever_case_it_arrives_in():
    """Header names are case-insensitive by spec and arrive in whatever case the sending
    server chose. Matching only "Reply-To" would silently miss "reply-to"."""
    for name in ("Reply-To", "reply-to", "REPLY-TO"):
        assert SYNC._reply_to(payload((name, "x@replies.example.com")), "bot@example.com")


def test_the_address_is_read_out_of_a_display_name():
    """`Yash Madaan <yash@…>` is one address written the way mail clients write it."""
    assert (SYNC._reply_to(payload(("Reply-To", "Yash Madaan <yash-x@replies.app.com>")),
                           "notifications@app.basecamp.com") == "yash-x@replies.app.com")


def test_a_missing_payload_is_not_an_error():
    """Not every message comes back with headers, and a mailbox pass must not die on one."""
    assert SYNC._reply_to({}, "a@b.com") is None
    assert SYNC._reply_to(None, "a@b.com") is None


# ── What it is allowed to conclude ──────────────────────────────────────────────

def test_a_reply_address_is_never_turned_into_a_relationship():
    """The distinction this column lives or dies on. `_reply_to` returns an address and
    nothing else - no name, no role, no "this is the customer". Anything that wants to know
    WHO someone is to this company has to answer that from company knowledge and the
    thread's history, because the mailbox receives this mail on the strength of the owner
    being a project member, not on the strength of the far end being a client."""
    out = SYNC._reply_to(
        payload(("Reply-To", '"Yash Madaan" <yash-madaan-Sez3Z8@replies.app.basecamp.com>')),
        "notifications@app.basecamp.com")
    assert out == "yash-madaan-sez3z8@replies.app.basecamp.com"
    assert not isinstance(out, dict)          # an address, never a record about a person
    assert "yash madaan" not in out           # the display name is not carried forward


def test_nothing_is_inferred_from_the_body_or_the_display_name():
    """The tempting version of this reads "Yash Madaan (Basecamp)" and decides the human is
    Yash. That is a guess about who someone is, made from prose, and it is exactly what the
    filter tier already forbids: evidence a sender SUPPLIED about itself may be acted on,
    something nobody stated may not. With no Reply-To header there is no fact here, however
    obvious the name makes it look."""
    p = payload(("From", '"Yash Madaan (Basecamp)" <notifications@app.basecamp.com>'))
    assert SYNC._reply_to(p, "notifications@app.basecamp.com") is None


def test_the_header_is_read_at_ingest_so_null_never_means_not_looked_yet():
    """Read on the way in, alongside every other field. A column that could also mean "we
    have not checked" would need a second pass to tell the two apart."""
    import inspect

    src = inspect.getsource(GmailInboxSync._store_one)
    assert "reply_to" in src
    assert "self._reply_to(payload" in src
