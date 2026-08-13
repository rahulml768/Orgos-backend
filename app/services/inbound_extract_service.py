"""Finding the real sender inside a forward.

The founder forwards a customer's email. The customer is now a name in the middle of a
body, and the mailbox they wrote to is a line of text underneath it - because forwarding
flattens a structured message into prose.

`original_to` is the one that matters, and not for the obvious reason: it decides which
address the reply goes FROM. A customer wrote to info@; a reply from rahul@ leaves their
thread and reads as a stranger answering a conversation they were not part of.

WHICH IS WHY THIS DOES NOT USE A MODEL. Triage uses one because deciding whether an email
is a request is a judgement. This is not a judgement - it is a lookup - and the two fail in
opposite ways. A pattern either finds `From: x@y.com` or finds nothing; a model asked to
extract headers always returns some, and a confidently wrong original_to is a reply sent
from the wrong mailbox, discovered after it has gone. Nothing found is a question for the
founder. Something invented is a mistake nobody sees.

THREE SOURCES, IN THIS ORDER:

  attachment  "Forward as attachment" keeps the original intact. Exact, no guessing.
  body        the forwarded block. Gmail, Outlook and Apple Mail each write it
              differently, and mobile clients differently again.
  none        no forwarded block. For an email the founder simply wrote themselves that
              is the CORRECT answer - there is no original - and it must not raise a
              question or invent a sender.
"""

from __future__ import annotations

import email
import re
from email import policy

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

#: Where the forwarded part begins. One per mail client, and none of them agreed on a
#: format - Gmail uses a dashed banner, Outlook a rule of underscores followed by headers,
#: Apple Mail a sentence. Matched case-insensitively because clients localise the casing
#: even when they keep the English.
_FORWARD_MARKERS = (
    re.compile(r"^-+\s*Forwarded message\s*-+\s*$", re.I | re.M),
    re.compile(r"^Begin forwarded message:\s*$", re.I | re.M),
    re.compile(r"^-+\s*Original Message\s*-+\s*$", re.I | re.M),
    # Outlook: a rule of underscores, then a From: line within the next few lines.
    re.compile(r"^_{5,}\s*$(?=(?:.*\n){0,6}?\s*From:)", re.I | re.M),
)

#: A header line inside that block. The value runs to the end of the line - folded headers
#: are not reproduced by any client when it writes this block as text.
def _header_re(name: str) -> re.Pattern:
    return re.compile(rf"^\s*{name}\s*:\s*(.+)$", re.I | re.M)


_FROM_RE = _header_re("From")
_TO_RE = _header_re("To")
_SUBJECT_RE = _header_re("Subject")
_DATE_RE = _header_re("(?:Date|Sent)")

_ADDR_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def first_address(line: str) -> str | None:
    """The first real address on a header line.

    `To: Rahul <rahul@x.com>, info@x.com` is one line carrying two recipients and a
    display name. The first address is the one the message was addressed to; the rest are
    copies, and treating a Cc as the mailbox to reply from would be a quiet mistake.
    """
    m = _ADDR_RE.search(line or "")
    return m.group(0).lower() if m else None


def extract_from_body(text: str) -> dict:
    """Pull the original's headers out of a forwarded block.

    Returns `{}` when there is no forwarded block at all - which is not a failure. An
    email the founder wrote themselves has no original inside it, and inventing one would
    be worse than admitting there is none.
    """
    body = text or ""
    start = None
    for marker in _FORWARD_MARKERS:
        m = marker.search(body)
        if m and (start is None or m.start() < start):
            start = m.start()
    if start is None:
        return {}

    # Only the block itself. Searching the whole body would happily read the FOUNDER's own
    # "From:" out of a signature, or pick up the second forward in a chain of them.
    block = body[start:start + 2000]
    found = {
        "original_from": (first_address(m.group(1)) if (m := _FROM_RE.search(block)) else None),
        "original_to": (first_address(m.group(1)) if (m := _TO_RE.search(block)) else None),
        "original_subject": (m.group(1).strip()[:500] if (m := _SUBJECT_RE.search(block)) else None),
        "original_date": (m.group(1).strip()[:200] if (m := _DATE_RE.search(block)) else None),
    }
    # A block we recognised but could read nothing out of is not the same as no block.
    # Saying "body" here is what lets the caller tell "this is a forward we failed on"
    # from "this was never a forward".
    return {k: v for k, v in found.items() if v} or {"_marker_only": True}


def extract_from_attachment(attachments: list) -> dict:
    """The original as a file - what "Forward as attachment" produces.

    Worth trying first: this is the real message with real headers, so nothing here is
    inferred. Everything the body parser does is reconstruction by comparison.
    """
    for att in attachments or []:
        name = str((att or {}).get("Name") or "").lower()
        ctype = str((att or {}).get("ContentType") or "").lower()
        if not (name.endswith(".eml") or "message/rfc822" in ctype):
            continue
        try:
            import base64

            raw = base64.b64decode((att or {}).get("Content") or "")
            msg = email.message_from_bytes(raw, policy=policy.default)
        except Exception as e:
            log.warning(f"inbound extract: could not read forwarded attachment: {e}")
            continue
        found = {
            "original_from": first_address(str(msg.get("From") or "")),
            "original_to": first_address(str(msg.get("To") or "")),
            "original_subject": (str(msg.get("Subject") or "").strip() or None),
            "original_date": (str(msg.get("Date") or "").strip() or None),
            "original_message_id": (str(msg.get("Message-ID") or "").strip() or None),
        }
        if any(found.values()):
            return {k: v for k, v in found.items() if v}
    return {}


ASK_TEXT = (
    "A customer email came through that I could not read the original details from - I "
    "cannot tell which of your addresses they wrote to, and replying from the wrong one "
    "breaks their thread. Which address should I reply from?"
)
SUBJECT_KIND = "inbound_reply_address"


class InboundExtractService:

    def extract(self, row: dict) -> dict:
        """Find the original behind one forwarded email and record it.

        Always writes `extracted_from`, including 'none', so a row is never looked at
        twice and "not extracted yet" stays distinguishable from "nothing to extract".
        """
        raw = row.get("raw") or {}

        found = extract_from_attachment(raw.get("Attachments") or [])
        source = "attachment" if found else None

        if not found:
            body = (raw.get("TextBody") or raw.get("StrippedTextReply") or "")
            parsed = extract_from_body(str(body))
            if parsed.get("_marker_only"):
                # A forward we recognised and could not read. This is the case that has to
                # ask - it is a real customer email whose reply address we do not know.
                source, found = "body", {}
            elif parsed:
                source, found = "body", parsed
            else:
                source = "none"

        fields = {**found, "extracted_from": source}
        try:
            supabase.table("inbound_emails").update(fields).eq("id", row.get("id")).execute()
        except Exception as e:
            log.warning(f"inbound extract: could not save for {row.get('id')}: {e}")
            return {"failed": str(e)[:120]}

        # Ask only when a reply is actually going to be needed AND we could not tell where
        # it should come from. A direct email (no forward) needs no question, and neither
        # does an fyi nobody is answering - a question with no purpose is the nagging the
        # open-questions table exists to prevent.
        if (source == "body" and not found.get("original_to")
                and row.get("kind") == "request"):
            self._ask_which_address(row)

        log.info(f"inbound extract [{source}]: from={found.get('original_from')} "
                 f"to={found.get('original_to')}")
        return fields

    def sweep(self, limit: int = 25) -> dict:
        """Anything triaged but not yet looked at, oldest first."""
        try:
            rows = (supabase.table("inbound_emails").select("*")
                    .is_("extracted_from", "null").not_.is_("kind", "null")
                    .order("received_at").limit(limit).execute().data or [])
        except Exception as e:
            log.warning(f"inbound extract sweep: could not list: {e}")
            return {"extracted": 0, "failed": 0}

        done = failed = 0
        for row in rows:
            try:
                out = self.extract(row)
            except Exception as e:
                log.warning(f"inbound extract sweep: {row.get('id')} raised: {e}")
                failed += 1
                continue
            failed += 1 if out.get("failed") else 0
            done += 0 if out.get("failed") else 1
        if done or failed:
            log.info(f"inbound extract sweep: {done} done, {failed} failed")
        return {"extracted": done, "failed": failed}

    @staticmethod
    def _ask_which_address(row: dict) -> None:
        """Put the question in front of the founder rather than guessing.

        Recording IS the asking - Alex reads open questions into context every turn - and
        the table's unique key on (subject_kind, subject_id) means a redelivery cannot ask
        the same thing twice.
        """
        try:
            from app.repositories.open_question_repository import OpenQuestionRepository

            OpenQuestionRepository().ask(
                row["company_id"], ASK_TEXT,
                subject_kind=SUBJECT_KIND, subject_id=str(row.get("id")),
                subject_label=(row.get("subject") or "a forwarded email")[:300],
            )
        except Exception as e:
            log.warning(f"inbound extract: could not record the question: {e}")
