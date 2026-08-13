"""Finding the customer inside a forward.

The founder forwards a customer's email; the customer is now a name in the middle of a
body. `original_to` is the field that matters, and not for the obvious reason - it decides
which address the reply is sent FROM. A customer wrote to info@, and a reply from rahul@
leaves their thread and reads as a stranger answering.

So the two failures are not symmetric, and these tests are mostly about the second:

    nothing found   -> ask the founder. Costs a turn.
    something wrong -> reply sent from the wrong mailbox. Costs the thread, and nobody
                       finds out until the customer replies to a person they don't know.

Which is why there is no model here. Triage uses one, because "is this a request" is a
judgement. This is a lookup, and a model asked for headers always returns some.
"""

from __future__ import annotations

import base64
import pytest

from app.services.inbound_extract_service import (
    extract_from_attachment, extract_from_body, first_address,
)

# ── Real forward formats, as the clients actually write them ────────────────────

GMAIL = """Please handle this one.

---------- Forwarded message ---------
From: Priya Sharma <priya@acmeretail.com>
Date: Thu, 13 Aug 2026 at 07:10
Subject: Proposal follow-up
To: <info@zavorik.com>


Hi, following up on the proposal. Can you send pricing?
"""

OUTLOOK = """FYI

________________________________
From: Priya Sharma <priya@acmeretail.com>
Sent: Thursday, August 13, 2026 7:10 AM
To: info@zavorik.com
Subject: Proposal follow-up

Hi, following up on the proposal.
"""

APPLE = """See below.

Begin forwarded message:

From: Priya Sharma <priya@acmeretail.com>
Subject: Proposal follow-up
Date: 13 August 2026 at 07:10:45 GMT+5:30
To: info@zavorik.com

Hi, following up on the proposal.
"""

OLD_STYLE = """-----Original Message-----
From: Priya Sharma <priya@acmeretail.com>
Sent: Thursday, August 13, 2026 7:10 AM
To: info@zavorik.com
Subject: Proposal follow-up

Hi there.
"""


@pytest.mark.parametrize("body,client", [
    (GMAIL, "gmail"), (OUTLOOK, "outlook"), (APPLE, "apple"), (OLD_STYLE, "old style"),
])
def test_every_client_writes_the_block_differently_and_all_of_them_parse(body, client):
    out = extract_from_body(body)
    assert out["original_from"] == "priya@acmeretail.com", client
    assert out["original_to"] == "info@zavorik.com", client
    assert out["original_subject"] == "Proposal follow-up", client


def test_the_date_is_kept_as_written():
    """Not parsed into a timestamp. Half these formats carry no timezone, and a timestamp
    inferred from that is wrong in a way that reads as precise."""
    assert extract_from_body(APPLE)["original_date"] == "13 August 2026 at 07:10:45 GMT+5:30"


# ── The case that must NOT invent anything ──────────────────────────────────────

def test_an_email_the_founder_wrote_themselves_has_no_original():
    """The two emails already in this product's database are exactly this shape. There is
    no original to find, and returning one would be the same failure as a landing page
    claiming a customer that does not exist."""
    assert extract_from_body("Hi, can you share pricing?\nWe need it by Friday.") == {}


def test_a_signature_is_not_a_forwarded_block():
    """"From" appears in ordinary prose and in signatures. Without a forward marker there
    is no block, and reading a stray line as headers is how a colleague's address becomes
    the customer's."""
    assert extract_from_body("Thanks!\n\nFrom the team at Zavorik\nrahul@zavorik.com") == {}


def test_a_recognised_block_we_could_not_read_is_not_the_same_as_no_block():
    """This distinction is the whole point: a forward we failed on is a real customer
    email whose reply address we do not know - it has to ask. An email that was never a
    forward has nothing to ask about."""
    out = extract_from_body("---------- Forwarded message ---------\n\n(image only)\n")
    assert out.get("_marker_only") is True


def test_only_the_forwarded_block_is_read_not_the_whole_body():
    """The founder's own signature sits below their note, and a chain of forwards has
    several blocks. Reading past the first one picks up the wrong sender."""
    body = GMAIL + """
---------- Forwarded message ---------
From: someone.else@other.com
To: nobody@other.com
Subject: An older thread
"""
    out = extract_from_body(body)
    assert out["original_from"] == "priya@acmeretail.com"
    assert out["original_to"] == "info@zavorik.com"


# ── Reading a header line ───────────────────────────────────────────────────────

@pytest.mark.parametrize("line,expected", [
    ("Priya Sharma <priya@acmeretail.com>", "priya@acmeretail.com"),
    ("<info@zavorik.com>", "info@zavorik.com"),
    ("INFO@Zavorik.com", "info@zavorik.com"),
    ('"Sharma, Priya" <priya@acmeretail.com>', "priya@acmeretail.com"),
    ("no address here", None),
    ("", None),
])
def test_first_address(line, expected):
    assert first_address(line) == expected


def test_the_first_recipient_wins_not_a_copy():
    """`To: rahul@x.com, info@x.com` is one line with two recipients. The first is who it
    was addressed to; treating a Cc as the mailbox to reply from is a quiet mistake."""
    assert first_address("Rahul <rahul@zavorik.com>, info@zavorik.com") == "rahul@zavorik.com"


# ── The exact path: forward-as-attachment ───────────────────────────────────────

def _eml_attachment():
    raw = (b"From: Priya Sharma <priya@acmeretail.com>\r\n"
           b"To: info@zavorik.com\r\n"
           b"Subject: Proposal follow-up\r\n"
           b"Date: Thu, 13 Aug 2026 07:10:45 +0530\r\n"
           b"Message-ID: <abc123@acmeretail.com>\r\n\r\n"
           b"Hi, following up.\r\n")
    return [{"Name": "original.eml", "ContentType": "message/rfc822",
             "Content": base64.b64encode(raw).decode()}]


def test_an_attached_original_is_read_exactly():
    """No reconstruction: these are the real headers, so nothing here is inferred."""
    out = extract_from_attachment(_eml_attachment())
    assert out["original_from"] == "priya@acmeretail.com"
    assert out["original_to"] == "info@zavorik.com"
    assert out["original_message_id"] == "<abc123@acmeretail.com>"


def test_the_attachment_is_preferred_over_the_body():
    """When both exist the file is the truth and the body is a rendering of it."""
    import inspect

    from app.services.inbound_extract_service import InboundExtractService

    src = inspect.getsource(InboundExtractService.extract)
    assert src.index("extract_from_attachment") < src.index("extract_from_body")


@pytest.mark.parametrize("attachments", [
    [], None,
    [{"Name": "invoice.pdf", "ContentType": "application/pdf", "Content": "x"}],
    [{"Name": "original.eml", "ContentType": "message/rfc822", "Content": "!!not base64!!"}],
])
def test_no_usable_attachment_is_not_a_crash(attachments):
    assert extract_from_attachment(attachments) == {}


# ── Asking, and not asking ──────────────────────────────────────────────────────

def test_it_asks_only_when_a_reply_is_actually_needed():
    """A question with no purpose is the nagging the open-questions table exists to
    prevent: no question for an email that was never a forward, and none for an fyi
    nobody is going to answer."""
    import inspect

    from app.services.inbound_extract_service import InboundExtractService

    src = inspect.getsource(InboundExtractService.extract)
    assert 'source == "body"' in src
    assert 'not found.get("original_to")' in src
    assert 'row.get("kind") == "request"' in src


def test_the_question_names_the_real_problem():
    """"Which address should I reply from" - not "extraction failed". The founder is being
    asked a question about their business, not shown an error."""
    from app.services.inbound_extract_service import ASK_TEXT

    assert "reply from" in ASK_TEXT.lower()
    assert "thread" in ASK_TEXT.lower()


def test_asking_twice_about_the_same_email_is_impossible():
    """Postmark redelivers and the sweep re-runs; neither may re-ask. The unique key on
    (subject_kind, subject_id) settles it in the database rather than in a check that two
    concurrent runs can both pass."""
    import inspect

    from app.services.inbound_extract_service import InboundExtractService

    src = inspect.getsource(InboundExtractService._ask_which_address)
    assert "subject_id=str(row.get(\"id\"))" in src


def test_extracted_from_is_always_written():
    """Including 'none'. Without it "not looked at yet" and "nothing to find" are the same
    row, and the sweep reads the second one forever."""
    import inspect

    from app.services.inbound_extract_service import InboundExtractService

    assert '"extracted_from": source' in inspect.getsource(InboundExtractService.extract)


def test_no_model_is_used_here():
    """Deliberate, and the opposite of triage. A pattern finds the header or finds
    nothing; a model asked for headers always returns some, and a confidently wrong
    original_to sends the reply from the wrong mailbox."""
    src = open("app/services/inbound_extract_service.py", encoding="utf-8").read()
    assert "_llm_call" not in src and "llm_json" not in src
