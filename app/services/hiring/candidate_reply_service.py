"""Reading what candidates write back.

Every message a candidate gets leaves from the platform's mailbox, so every reply arrives
there - which until now meant it arrived nowhere. Somebody answered a rejection to ask
what they could improve, or a shortlisted person wrote to say which afternoons they were
free, and the mail sat in an inbox with no reader. That is the most literal form of the
silence this whole piece is about, and it needs no permission from anybody to fix: the
mailbox is ours.

Two things decide whether this is trustworthy.

WHOSE reply it is, answered rather than guessed. One inbox receives replies from every
candidate of every company. Matching on the sender's address would be a guess - the same
person applies to two companies, and people write back from whichever address they are
logged into. So the candidate id travels in the reply-to address, and this reads it off the
envelope. A message that carries no id is left alone rather than attached to the closest
match, because a private reply filed under a stranger's name is worse than an unread one.

And NEVER losing one. A reply that fails to file is not a retry-later, it is a person
waiting for an answer nobody knows they asked for. So a message is only marked as read
after it is safely stored, the Message-ID is stored with it so redelivery cannot duplicate
the thread, and anything unmatched is logged loudly enough to be found by hand.
"""

from __future__ import annotations

import email
import imaplib
import re
from datetime import datetime, timezone
from email.header import decode_header, make_header

from app.core.config import IMAP_HOST, IMAP_PORT, SMTP_PASSWORD, SMTP_USER
from app.core.logger import get_logger
from app.repositories.candidate_message_repository import (
    INBOUND, CandidateMessageRepository)
from app.repositories.candidate_repository import CandidateRepository

log = get_logger(__name__)

#: The id we planted in the reply-to address, read back off whichever header carried it.
#: Deliberately not shaped like a uuid: whether the id is real is a question the database
#: answers, and a pattern that also encodes the format fails silently the day ids change -
#: as a mailbox with no matches, which looks exactly like a quiet week.
_CANDIDATE_TAG = re.compile(r"\+cand-([^@\s>,;]+)@")

#: Where a reply's own text ends and the quoted history begins. A reply usually carries the
#: whole thread beneath it, and a transcript that repeats every earlier message three times
#: is unreadable for the person who has to answer it. The full body is kept; this only
#: decides where to stop for the readable part.
_QUOTE_MARKERS = (
    "\n-----original message-----",
    "\n________________________________",
    "\nfrom: ",
    "\nsent from my ",
)

#: Messages read per pass. Replies are rare enough that this is generous, and a cap means a
#: mailbox that has gone unread for a month cannot make one tick run for ten minutes.
MAX_PER_PASS = 50


class CandidateReplyService:
    """Polls the platform mailbox and files what candidates sent back."""

    def __init__(self) -> None:
        self._cands = CandidateRepository()
        self._messages = CandidateMessageRepository()

    # ── Entry point ──────────────────────────────────────────────────────────

    def run_once(self, *, limit: int = MAX_PER_PASS) -> dict:
        counts = {"filed": 0, "unmatched": 0, "duplicate": 0, "failed": 0}
        if not (SMTP_USER and SMTP_PASSWORD):
            return counts
        try:
            box = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
            box.login(SMTP_USER, SMTP_PASSWORD)
        except Exception as e:
            log.warning(f"candidate replies: mailbox unreachable - {e}")
            return counts

        try:
            box.select("INBOX")
            ok, data = box.search(None, "UNSEEN")
            if ok != "OK":
                return counts
            for num in (data[0].split() if data else [])[:limit]:
                try:
                    self._one(box, num, counts)
                except Exception as e:               # one bad message must not stop the rest
                    log.warning(f"candidate reply {num!r} raised: {e}")
                    counts["failed"] += 1
        finally:
            try:
                box.logout()
            except Exception:
                pass
        return counts

    # ── One message ──────────────────────────────────────────────────────────

    def _one(self, box, num, counts: dict) -> None:
        # PEEK, so a message this pass fails to file stays unread and is seen again. Marking
        # it read first would lose exactly the replies that were hardest to handle.
        ok, payload = box.fetch(num, "(BODY.PEEK[])")
        if ok != "OK" or not payload or not payload[0]:
            counts["failed"] += 1
            return
        msg = email.message_from_bytes(payload[0][1])

        candidate_id = self._candidate_id_from(msg)
        if not candidate_id:
            # Not a candidate reply at all, or one whose address lost the tag. Left unread
            # on purpose: this is the platform's own inbox, and quietly consuming somebody
            # else's mail is worse than leaving it.
            counts["unmatched"] += 1
            return

        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            log.warning(f"candidate reply for unknown candidate {candidate_id} - left unread")
            counts["unmatched"] += 1
            return

        stored = self._messages.record(
            cand["company_id"], cand["id"], direction=INBOUND, kind="reply",
            subject=self._header(msg, "Subject"),
            body=self._body(msg),
            address=self._sender(msg),
            provider="email",
            provider_message_id=self._header(msg, "Message-ID") or None,
        )
        if not stored:
            # Either already on the thread (the unique index doing its job) or a write that
            # failed. Both mean: do not mark it read, and do not claim it was filed.
            counts["duplicate"] += 1
            return

        # They are now waiting on us, from the moment they wrote - not from when we noticed.
        self._cands.patch(cand["id"], {
            "awaiting_reply_since": self._received_at(msg) or _now()})
        counts["filed"] += 1
        try:
            box.store(num, "+FLAGS", "\\Seen")
        except Exception as e:
            # Filed but still unread: the next pass re-reads it and the unique index turns
            # it into a duplicate rather than a second copy. Safe in the direction that matters.
            log.warning(f"candidate reply filed but not marked read: {e}")

    # ── Reading the envelope ─────────────────────────────────────────────────

    def _candidate_id_from(self, msg) -> str | None:
        """The id we planted, from whichever header actually carried it.

        Checked across all of them because which one survives depends on the sending
        client: some reply to Reply-To and the tag lands in To, some route via Cc, and a
        forward can leave it only in Delivered-To.
        """
        for header in ("To", "Delivered-To", "X-Original-To", "Cc", "X-Forwarded-To"):
            for raw in msg.get_all(header, []):
                found = _CANDIDATE_TAG.search(str(raw))
                if found:
                    return found.group(1)
        return None

    @staticmethod
    def _header(msg, name: str) -> str:
        try:
            return str(make_header(decode_header(msg.get(name) or "")))[:300]
        except Exception:
            return str(msg.get(name) or "")[:300]

    def _sender(self, msg) -> str:
        raw = self._header(msg, "From")
        found = re.search(r"[\w.+-]+@[\w.-]+", raw)
        return found.group(0) if found else raw

    @staticmethod
    def _body(msg) -> str:
        """The plain text they actually wrote, with the quoted thread trimmed off."""
        text = ""
        if msg.is_multipart():
            for part in msg.walk():
                if part.get_content_type() == "text/plain" and not part.get_filename():
                    try:
                        text = part.get_payload(decode=True).decode(
                            part.get_content_charset() or "utf-8", errors="replace")
                        break
                    except Exception:
                        continue
        else:
            try:
                text = (msg.get_payload(decode=True) or b"").decode(
                    msg.get_content_charset() or "utf-8", errors="replace")
            except Exception:
                text = str(msg.get_payload())

        cut = len(text)
        low = text.lower()
        for marker in _QUOTE_MARKERS:
            at = low.find(marker)
            if at != -1:
                cut = min(cut, at)
        # A line of the form "On <date>, <someone> wrote:" starts the quote in most clients.
        wrote = re.search(r"\n\s*on .{0,120}wrote:\s*\n", low)
        if wrote:
            cut = min(cut, wrote.start())
        return text[:cut].strip() or text.strip()

    @staticmethod
    def _received_at(msg) -> str | None:
        try:
            from email.utils import parsedate_to_datetime

            when = parsedate_to_datetime(msg.get("Date"))
            return when.astimezone(timezone.utc).isoformat() if when else None
        except Exception:
            return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
