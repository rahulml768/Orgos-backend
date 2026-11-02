"""Reading what a candidate wrote back.

One mailbox receives replies from every candidate of every company, so the two things that
decide whether this is trustworthy are knowing WHOSE reply it is without guessing, and
never losing one.
"""

import email as emaillib

from app.services.hiring.candidate_reply_service import CandidateReplyService


def _svc(candidate=None, record_returns=True):
    svc = CandidateReplyService.__new__(CandidateReplyService)
    patched, recorded = [], []

    class Cands:
        def get_by_id(self, cid):
            return dict(candidate) if candidate and cid == candidate["id"] else None

        def patch(self, cid, data):
            patched.append((cid, data))
            return {}

    class Messages:
        def record(self, company_id, candidate_id, **kw):
            recorded.append({"candidate_id": candidate_id, **kw})
            return {"id": "m1"} if record_returns else None

    svc._cands = Cands()
    svc._messages = Messages()
    return svc, patched, recorded


class _Box:
    """Just enough IMAP to see what the service does with a message."""

    def __init__(self, raw):
        self.raw = raw
        self.flags = []

    def fetch(self, num, what):
        return "OK", [(b"1", self.raw)]

    def store(self, num, flag, value):
        self.flags.append(value)
        return "OK", []


def _raw(to="hiring+cand-abc-123@agentra.live", body="Thanks - I am free Tuesday.",
         message_id="<m-1@mail.com>", subject="Re: Your application"):
    return (f"From: Priya Raman <priya@example.com>\r\n"
            f"To: {to}\r\n"
            f"Subject: {subject}\r\n"
            f"Message-ID: {message_id}\r\n"
            f"Date: Mon, 3 Aug 2026 10:00:00 +0000\r\n"
            f"Content-Type: text/plain; charset=utf-8\r\n\r\n"
            f"{body}\r\n").encode()


CAND = {"id": "abc-123", "company_id": "co1", "name": "Priya Raman"}


# ── Whose reply it is ────────────────────────────────────────────────────────

def test_the_reply_is_matched_by_the_id_in_the_address():
    svc, _, recorded = _svc(CAND)
    counts = {"filed": 0, "unmatched": 0, "duplicate": 0, "failed": 0}
    svc._one(_Box(_raw()), b"1", counts)

    assert counts["filed"] == 1
    assert recorded[0]["candidate_id"] == "abc-123"
    assert recorded[0]["address"] == "priya@example.com"


def test_a_message_with_no_id_is_left_alone_not_guessed_at():
    """This is the platform's own inbox. Filing somebody's private mail under the closest
    matching candidate is worse than leaving it unread."""
    svc, _, recorded = _svc(CAND)
    counts = {"filed": 0, "unmatched": 0, "duplicate": 0, "failed": 0}
    box = _Box(_raw(to="hello@agentra.live"))
    svc._one(box, b"1", counts)

    assert counts["unmatched"] == 1
    assert recorded == []
    assert box.flags == []            # and it stays unread


def test_a_reply_for_a_candidate_that_no_longer_exists_is_not_swallowed():
    svc, _, recorded = _svc(candidate=None)
    counts = {"filed": 0, "unmatched": 0, "duplicate": 0, "failed": 0}
    box = _Box(_raw())
    svc._one(box, b"1", counts)

    assert counts["unmatched"] == 1
    assert box.flags == []


def test_the_id_is_found_wherever_the_client_left_it():
    """Which header survives depends on the sending client."""
    for header in ("To", "Cc", "Delivered-To", "X-Original-To"):
        raw = (f"From: a@b.com\r\n{header}: hiring+cand-xyz-9@agentra.live\r\n"
               f"Subject: Re:\r\n\r\nhi\r\n").encode()
        msg = emaillib.message_from_bytes(raw)
        svc, _, _ = _svc(CAND)
        assert svc._candidate_id_from(msg) == "xyz-9", header


# ── Never losing one ─────────────────────────────────────────────────────────

def test_a_reply_that_could_not_be_stored_stays_unread():
    """A reply that fails to file is a person waiting for an answer nobody knows they
    asked for - so it must come back next pass."""
    svc, patched, _ = _svc(CAND, record_returns=False)
    counts = {"filed": 0, "unmatched": 0, "duplicate": 0, "failed": 0}
    box = _Box(_raw())
    svc._one(box, b"1", counts)

    assert counts["filed"] == 0
    assert box.flags == []
    assert patched == []              # and they are not marked as waiting on a half-write


def test_the_message_id_travels_with_it_so_redelivery_cannot_duplicate():
    svc, _, recorded = _svc(CAND)
    svc._one(_Box(_raw(message_id="<abc@mail>")), b"1",
             {"filed": 0, "unmatched": 0, "duplicate": 0, "failed": 0})

    assert recorded[0]["provider_message_id"] == "<abc@mail>"


def test_a_filed_reply_marks_them_as_waiting_from_when_they_wrote():
    """Not from when we happened to notice - the wait started at their end."""
    svc, patched, _ = _svc(CAND)
    svc._one(_Box(_raw()), b"1", {"filed": 0, "unmatched": 0, "duplicate": 0, "failed": 0})

    cid, data = patched[0]
    assert cid == "abc-123"
    assert data["awaiting_reply_since"].startswith("2026-08-03T10:00")


# ── What the thread shows ────────────────────────────────────────────────────

def test_the_quoted_history_is_trimmed_off_what_they_actually_wrote():
    """A reply carries the whole thread beneath it, and a transcript that repeats every
    earlier message is unreadable for whoever has to answer."""
    body = ("Tuesday afternoon works for me.\r\n\r\n"
            "On Mon, 3 Aug 2026, Acme Hiring wrote:\r\n"
            "> Your application is moving forward\r\n> ...\r\n")
    svc, _, recorded = _svc(CAND)
    svc._one(_Box(_raw(body=body)), b"1",
             {"filed": 0, "unmatched": 0, "duplicate": 0, "failed": 0})

    text = recorded[0]["body"]
    assert "Tuesday afternoon works" in text
    assert "moving forward" not in text


def test_an_empty_reply_still_records_something_rather_than_vanishing():
    svc, _, recorded = _svc(CAND)
    svc._one(_Box(_raw(body="")), b"1",
             {"filed": 0, "unmatched": 0, "duplicate": 0, "failed": 0})

    assert len(recorded) == 1
    assert recorded[0]["subject"] == "Re: Your application"


# ── Answering clears the wait ────────────────────────────────────────────────

def test_sending_anything_clears_the_waiting_flag():
    """'We replied' and 'an outbound message exists' are the same fact, so the flag is
    cleared where the message is written, not by whoever remembers."""
    from app.repositories.candidate_message_repository import CandidateMessageRepository

    repo = CandidateMessageRepository.__new__(CandidateMessageRepository)
    repo._table = "candidate_messages"
    cleared = []

    class DB:
        def table(self, name):
            self.name = name
            return self

        def insert(self, row):
            self.row = row
            return self

        def update(self, data):
            cleared.append(data)
            return self

        def eq(self, *a):
            return self

        def execute(self):
            return type("R", (), {"data": [{"id": "m1"}]})()

    repo._db = DB()
    repo.record("co1", "c1", direction="outbound", kind="advanced")

    assert cleared == [{"awaiting_reply_since": None}]
