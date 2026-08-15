"""Step 2: reading a tapped button back off the webhook.

Before this, a tap arrived as `type: "interactive"`, missed `_TEXT_TYPES`, and fell into
`_unsupported` - which answered "I can only read text right now" and left the approval
pending. The founder taps Approve and is told the tap was unreadable.

Two things about WhatsApp shape everything here, and both differ from Slack:

  THE ID IS ALL THERE IS. Slack hands back a response_url that can be used to look the
  interaction up. Meta hands back exactly the string we sent, so the id carries both the
  decision and what it was about - and `button_id` / `read_button_id` live next to each
  other so a build and a parse cannot drift into buttons that come back meaning nothing.

  THE SENDER'S PHONE IS THE AUTHORITY. Slack's workspace is the boundary: a click came from
  an authenticated member of it. There is no workspace here, and the phone is the same thing
  the gateway already uses to map an ordinary message to a company.

Only PARSING is tested here. Nothing yet acts on a decision - that is step 3.
"""

from __future__ import annotations

import json

import pytest

from app.messaging.adapters import whatsapp as wa
from app.messaging.adapters.whatsapp import (DECISIONS, WhatsAppAdapter, button_id,
                                             parse_interactivity, read_button_id)

ADAPTER = WhatsAppAdapter()


def webhook(*, btn_id="approve::a1b2c3", title="Approve", sender="919876543210",
            interactive_type="button_reply", msg_type="interactive"):
    message = {"from": sender, "id": "wamid.TAP", "type": msg_type,
               "interactive": {"type": interactive_type,
                               interactive_type: {"id": btn_id, "title": title}}}
    return json.dumps({
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"value": {
            "metadata": {"phone_number_id": "PNID"},
            "contacts": [{"wa_id": sender, "profile": {"name": "Rahul"}}],
            "messages": [message],
        }}]}],
    }).encode()


# ── The id, built and read in one place ─────────────────────────────────────────

def test_an_id_survives_a_round_trip():
    assert read_button_id(button_id("approve", "a1b2c3")) == ("approve", "a1b2c3")
    assert read_button_id(button_id("reject", "a1b2c3")) == ("reject", "a1b2c3")


def test_only_the_two_real_decisions_are_accepted():
    """Whatever is downstream turns this string into an action on somebody's mail. A word
    we do not recognise is a button from another feature, an older format, or a person
    typing - none of which should decide an approval."""
    assert DECISIONS == ("approve", "reject")
    for junk in ("delete", "send", "approve_all", "", "yes"):
        assert read_button_id(f"{junk}::a1b2c3") == ("", "")


def test_an_id_with_no_approval_is_refused():
    assert read_button_id("approve::") == ("", "")
    assert read_button_id("approve") == ("", "")


def test_an_approval_id_containing_the_separator_keeps_its_tail():
    """partition, not split: the decision is the FIRST field and everything after it is the
    id, so an id that happens to contain the separator is not silently truncated."""
    assert read_button_id("approve::a::b") == ("approve", "a::b")


def test_case_and_padding_do_not_change_the_decision():
    assert read_button_id(" Approve :: a1b2c3 ") == ("approve", "a1b2c3")


# ── Reading the webhook ─────────────────────────────────────────────────────────

def test_a_tapped_button_is_parsed_into_a_decision():
    out = parse_interactivity(webhook())
    assert out["decision"] == "approve"
    assert out["approval_id"] == "a1b2c3"
    assert out["sender"] == "919876543210"
    assert out["user_name"] == "Rahul"
    assert out["message_id"] == "wamid.TAP"


def test_reject_is_parsed_too():
    assert parse_interactivity(webhook(btn_id="reject::a1b2c3",
                                       title="Reject"))["decision"] == "reject"


def test_a_list_picker_is_not_one_of_ours():
    """Meta wraps two different things in `interactive`. Matching on the wrapper alone would
    claim a picker we never send."""
    assert parse_interactivity(webhook(interactive_type="list_reply")) is None


@pytest.mark.parametrize("raw", [
    b"", b"not json", b"{}",
    json.dumps({"object": "something_else"}).encode(),
    json.dumps({"object": "whatsapp_business_account", "entry": []}).encode(),
])
def test_junk_and_other_payloads_are_ignored(raw):
    assert parse_interactivity(raw) is None


def test_a_plain_text_message_is_not_a_decision():
    body = json.dumps({"object": "whatsapp_business_account", "entry": [{"changes": [
        {"value": {"metadata": {"phone_number_id": "P"},
                   "messages": [{"from": "91987", "id": "w1", "type": "text",
                                 "text": {"body": "approve::a1b2c3"}}]}}]}]}).encode()
    assert parse_interactivity(body) is None


def test_an_unknown_id_format_is_refused_rather_than_guessed():
    assert parse_interactivity(webhook(btn_id="something-else")) is None


# ── And it no longer reaches the conversation ───────────────────────────────────

def test_a_tap_is_not_handed_to_alex_as_a_typed_message():
    """The bug this step exists to fix. `parse` returning a message would put "Approve" in
    front of Alex as though someone had typed it: she would answer it, the approval would
    still be pending, and the founder would think they had approved something."""
    assert ADAPTER.parse({}, webhook()) is None


def test_a_tap_no_longer_gets_the_i_can_only_read_text_reply(monkeypatch):
    """Before this, a tap missed `_TEXT_TYPES` and fell into `_unsupported`, which SENDS a
    message. Being told the tap was unreadable is worse than silence - it says the feature
    is broken at the exact moment it was used correctly."""
    sent = []
    monkeypatch.setattr(wa, "send_text",
                        lambda to, msg, **kw: sent.append(msg) or {})
    assert ADAPTER.parse({}, webhook()) is None
    assert sent == []


def test_a_genuinely_unsupported_type_still_gets_an_answer(monkeypatch):
    """The change must not cost the reply that voice notes and photos rightly get."""
    sent = []
    monkeypatch.setattr(wa, "send_text", lambda to, msg, **kw: sent.append(msg) or {})
    body = json.dumps({"object": "whatsapp_business_account", "entry": [{"changes": [
        {"value": {"metadata": {"phone_number_id": "P"},
                   "messages": [{"from": "91987", "id": "w1", "type": "audio"}]}}]}]}).encode()
    assert ADAPTER.parse({}, body) is None
    assert sent and "only read text" in sent[0]
