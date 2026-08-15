"""Step 1 of approvals on WhatsApp: sending a message with tappable buttons.

An approval is the one thing that genuinely needs the person rather than a conversation
with them. Asking for it in prose - "reply YES to approve" - puts the work of composing an
answer onto someone holding a phone, and gets back "yes ok" three messages later attached
to nothing in particular. Slack solved this with Block Kit; this is the same idea where the
founder actually is.

Only the OUTBOUND half is tested here, because only the outbound half exists yet. Tapping a
button still lands in `_unsupported` and gets told "I can only read text right now" - that
is step 2, deliberately not started.

Meta's limits are enforced in our code rather than discovered at send time: the Graph API
rejects the entire message for any one of them, and the rejection arrives as a generic 400
that reads like a broken integration rather than a title two characters too long.
"""

from __future__ import annotations

import pytest

from app.messaging.adapters import whatsapp as wa


@pytest.fixture
def sent(monkeypatch):
    """Capture the payload instead of calling Meta."""
    box = {}

    def fake_call(path, body, timeout=15):
        box["path"], box["body"] = path, body
        return {"messages": [{"id": "wamid.TEST"}]}

    monkeypatch.setattr(wa, "_call", fake_call)
    return box


def buttons_of(box):
    return box["body"]["interactive"]["action"]["buttons"]


# ── The shape Meta expects ──────────────────────────────────────────────────────

def test_it_sends_an_interactive_button_message(sent):
    wa.send_buttons("+91 98765 43210", "Reply to Rachel?",
                    [("approve::e-1", "Approve"), ("reject::e-1", "Reject")])
    body = sent["body"]
    assert body["type"] == "interactive"
    assert body["interactive"]["type"] == "button"
    assert body["interactive"]["body"]["text"] == "Reply to Rachel?"
    assert [b["reply"]["title"] for b in buttons_of(sent)] == ["Approve", "Reject"]


def test_the_id_travels_verbatim_because_nothing_can_look_it_up_later(sent):
    """There is no equivalent of Slack's response_url here. Whatever the webhook hands back
    when they tap is all we will ever have, so the id has to carry both the decision and
    what it was about."""
    wa.send_buttons("919876543210", "x", [("approve::abc-123", "Approve")])
    assert buttons_of(sent)[0]["reply"]["id"] == "approve::abc-123"


def test_the_number_is_normalised_like_everywhere_else(sent):
    """A founder types +91 98765 43210; Meta wants 919876543210. The same person in two
    formats is two people to an API."""
    wa.send_buttons("+91 98765-43210", "x", [("a", "Approve")])
    assert sent["body"]["to"] == "919876543210"


def test_a_reply_context_is_attached_when_given(sent):
    wa.send_buttons("91987", "x", [("a", "Approve")], reply_to="wamid.PREV")
    assert sent["body"]["context"] == {"message_id": "wamid.PREV"}


def test_no_context_key_when_not_replying(sent):
    wa.send_buttons("91987", "x", [("a", "Approve")])
    assert "context" not in sent["body"]


# ── Meta's limits, enforced before Meta sees it ─────────────────────────────────

def test_only_three_buttons_are_sent(sent):
    wa.send_buttons("91987", "x", [(f"id{i}", f"B{i}") for i in range(6)])
    assert len(buttons_of(sent)) == wa.BUTTON_MAX == 3


def test_a_long_title_is_trimmed_to_what_fits_on_the_button(sent):
    wa.send_buttons("91987", "x", [("a", "Approve and send this reply now")])
    assert len(buttons_of(sent)[0]["reply"]["title"]) == wa.BUTTON_TITLE_MAX


def test_a_long_id_is_trimmed(sent):
    wa.send_buttons("91987", "x", [("a" * 400, "Approve")])
    assert len(buttons_of(sent)[0]["reply"]["id"]) == wa.BUTTON_ID_MAX


def test_a_long_body_is_truncated_rather_than_split(sent):
    """`send_text` splits; this must not. Meta allows one interactive message, so a second
    chunk would arrive as plain text with no buttons on it - which reads as the question
    being asked twice and answered once."""
    wa.send_buttons("91987", "y" * 3000, [("a", "Approve")])
    assert len(sent["body"]["interactive"]["body"]["text"]) == wa.BODY_MAX
    assert sent["path"].endswith("/messages")          # one call, not several


# ── What it refuses to send ─────────────────────────────────────────────────────

@pytest.mark.parametrize("to,text,buttons", [
    ("", "x", [("a", "Approve")]),          # nobody to send to
    ("91987", "", [("a", "Approve")]),      # nothing to say
    ("91987", "x", []),                     # no buttons: this is just a text message
])
def test_it_sends_nothing_when_a_required_part_is_missing(sent, to, text, buttons):
    assert wa.send_buttons(to, text, buttons) == {}
    assert "body" not in sent


def test_a_button_missing_an_id_or_title_is_dropped_not_sent_blank(sent):
    """A button with no id cannot be acted on when it comes back; one with no title renders
    as a blank the founder is invited to tap. Dropping it beats failing the approval."""
    wa.send_buttons("91987", "x", [("", "Approve"), ("reject::e-1", ""),
                                   ("approve::e-1", "Approve")])
    assert [b["reply"]["id"] for b in buttons_of(sent)] == ["approve::e-1"]


def test_nothing_is_sent_when_every_button_was_unusable(sent):
    assert wa.send_buttons("91987", "x", [("", ""), ("", "Approve")]) == {}
    assert "body" not in sent


# ── Failure is reported, never faked ────────────────────────────────────────────

def test_an_error_from_meta_is_returned_rather_than_swallowed(monkeypatch):
    """Outside Meta's 24-hour window this is rejected. A caller that believes it delivered
    an approval nobody can see is worse than one that knows it failed - the app and Slack
    are still carrying it."""
    monkeypatch.setattr(wa, "_call", lambda p, b, timeout=15: {"error": {"code": 131047}})
    res = wa.send_buttons("91987", "x", [("a", "Approve")])
    assert res["error"]["code"] == 131047
    assert not wa.sent_message_id(res)
