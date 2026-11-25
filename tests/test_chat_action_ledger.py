"""A chat-confirmed action is claimed before it is sent and leaves a receipt Alex can read.

Measured: the founder sent a meeting email with Confirm & Run, said "yes" to the calendar, and
Alex answered that the email "is still a draft" - nothing in the thread said it went out. The
card also came back unsent on reload, one click from sending the same email twice.
"""

from __future__ import annotations

import copy
import uuid
from datetime import datetime, timedelta, timezone

from app.services.integrations.chat_action_ledger import ChatActionLedger, receipt_text

NOW = datetime(2026, 11, 26, 4, 28, tzinfo=timezone.utc)
PROPS = {"to": "rahulmittal.768@gmail.com", "subject": "Agentra Discussion - Meeting Tomorrow",
         "body": "Hi Rahul,\n\nI'd like to schedule a meeting tomorrow at 11:00 AM IST."}
DRAFT = {"type": "tool_action_draft", "provider": "gmail", "action_name": "gmail-send-email",
         "action_label": "Send meeting request email to Rahul", "props": PROPS}


class _Messages:
    """chat_messages, with compare-and-set behaving like the JSONB equality update."""

    def __init__(self, rows):
        self.rows = rows

    def get_by_session(self, session_id):
        return [copy.deepcopy(r) for r in self.rows if r["session_id"] == session_id]

    def add(self, session_id, role, content, metadata=None):
        row = {"id": uuid.uuid4().hex, "session_id": session_id, "role": role,
               "content": content, "metadata": metadata or {}}
        self.rows.append(row)
        return row

    def update_metadata(self, message_id, patch):
        row = next(r for r in self.rows if r["id"] == message_id)
        row["metadata"] = {**row["metadata"], **patch}
        return row

    def compare_and_set_metadata(self, message_id, session_id, expected, patch):
        row = next((r for r in self.rows if r["id"] == message_id and r["session_id"] == session_id), None)
        if not row or row["metadata"] != expected:
            return None
        row["metadata"] = {**expected, **patch}
        return row


def _thread():
    return _Messages([
        {"id": "u1", "session_id": "s1", "role": "user", "content": "send Rahul an email", "metadata": {}},
        {"id": "a1", "session_id": "s1", "role": "assistant",
         "content": "Draft ready - review above and click Confirm to send.",
         "metadata": {"pending_action": copy.deepcopy(DRAFT)}},
    ])


def test_a_confirmed_send_is_claimed_then_recorded_where_alex_reads():
    msgs = _thread()
    ledger = ChatActionLedger(msgs)
    claim = ledger.begin("s1", "gmail", "gmail-send-email", PROPS, now=NOW)
    assert claim.state == "go" and claim.message_id == "a1"
    assert msgs.rows[1]["metadata"]["pending_action"]["executed"]["status"] == "sending"

    ledger.finish(claim, "s1", "gmail", "gmail-send-email", PROPS,
                  {"success": True, "message": "Done - gmail send email."}, now=NOW)
    assert msgs.rows[1]["metadata"]["pending_action"]["executed"]["status"] == "sent"
    receipt = msgs.rows[-1]
    assert receipt["role"] == "assistant" and receipt["metadata"]["action_receipt"]["status"] == "sent"
    assert "Sent via Gmail" in receipt["content"]
    assert "rahulmittal.768@gmail.com" in receipt["content"] and "Meeting Tomorrow" in receipt["content"]
    assert "I'd like to schedule" not in receipt["content"]          # the body stays in the card


def test_the_same_card_cannot_send_twice():
    msgs = _thread()
    ledger = ChatActionLedger(msgs)
    first = ledger.begin("s1", "gmail", "gmail-send-email", PROPS, now=NOW)
    # A second click / tab while the first is still sending.
    assert ledger.begin("s1", "gmail", "gmail-send-email", PROPS, now=NOW).state == "sending"
    ledger.finish(first, "s1", "gmail", "gmail-send-email", PROPS, {"success": True}, now=NOW)
    # After a reload, the card is already sent.
    assert ledger.begin("s1", "gmail", "gmail-send-email", PROPS, now=NOW + timedelta(hours=1)).state == "sent"


def test_a_failed_send_can_be_tried_again_and_alex_hears_it_failed():
    msgs = _thread()
    ledger = ChatActionLedger(msgs)
    claim = ledger.begin("s1", "gmail", "gmail-send-email", PROPS, now=NOW)
    ledger.finish(claim, "s1", "gmail", "gmail-send-email", PROPS,
                  {"success": False, "error": "Connection expired."}, now=NOW)
    assert msgs.rows[-1]["content"].startswith("Not sent")
    assert "Connection expired." in msgs.rows[-1]["content"]
    assert ledger.begin("s1", "gmail", "gmail-send-email", PROPS, now=NOW).state == "go"


def test_a_send_that_died_mid_way_does_not_lock_the_card_forever():
    msgs = _thread()
    ledger = ChatActionLedger(msgs)
    ledger.begin("s1", "gmail", "gmail-send-email", PROPS, now=NOW)   # never finished
    assert ledger.begin("s1", "gmail", "gmail-send-email", PROPS, now=NOW + timedelta(minutes=1)).state == "sending"
    assert ledger.begin("s1", "gmail", "gmail-send-email", PROPS, now=NOW + timedelta(minutes=5)).state == "go"


def test_a_new_draft_of_the_same_email_is_its_own_card():
    msgs = _thread()
    ledger = ChatActionLedger(msgs)
    first = ledger.begin("s1", "gmail", "gmail-send-email", PROPS, now=NOW)
    ledger.finish(first, "s1", "gmail", "gmail-send-email", PROPS, {"success": True}, now=NOW)
    # "Send it again" - Alex proposes the same email in a new message.
    msgs.add("s1", "assistant", "Draft ready - review above and click Confirm to send.",
             {"pending_action": copy.deepcopy(DRAFT)})
    again = ledger.begin("s1", "gmail", "gmail-send-email", PROPS, now=NOW + timedelta(minutes=10))
    assert again.state == "go" and again.message_id == msgs.rows[-1]["id"]


def test_a_card_with_no_stored_message_still_leaves_a_receipt():
    msgs = _Messages([])
    ledger = ChatActionLedger(msgs)
    claim = ledger.begin("s1", "gmail", "gmail-send-email", PROPS, now=NOW)
    assert claim.state == "go" and claim.message_id is None
    ledger.finish(claim, "s1", "gmail", "gmail-send-email", PROPS, {"success": True}, now=NOW)
    assert msgs.rows[-1]["metadata"]["action_receipt"]["status"] == "sent"


def test_the_receipt_names_short_facts_only():
    text = receipt_text("Post to LinkedIn", "linkedin", {"visibility": "PUBLIC", "text": "x" * 400}, {"success": True})
    assert text == "Sent via Linkedin, confirmed by you: Post to LinkedIn (visibility: PUBLIC)."
