"""The day a working Gmail connection sent nothing.

Reported from the running product, and it cost a full day. Every send came back "Gmail
needs reconnecting". The founder reconnected repeatedly; the connection was ACTIVE the
whole time and a read-only call against that same connection returned 200.

Two defects, and the second one is what made the first unfindable:

  We POSTed /tools/execute with camelCase keys and the slug in the body. Composio answers
  that route with 403 "This scoped API key cannot be used for POST /api/v3.1/tools/execute
  - this route is not covered by any scoped-key permission". The working shape puts the
  slug in the PATH and takes snake_case.

  `_to_result` treated every 403 as an expired user grant. So a refusal of OUR key was
  reported as THEIR connection expiring, and the fix offered - reconnect - could not
  possibly have worked. The status code carries two different causes; only the body says
  which, and nothing was reading the body.

The request shape is asserted rather than exercised, because the thing that broke was the
shape itself: a test that mocked the call would have agreed with the bug.
"""

import asyncio

import pytest

from app.integrations.composio import ComposioProvider

KEY_403 = {"error": {"message":
    "This scoped API key cannot be used for POST /api/v3.1/tools/execute. "
    "This route is not covered by any scoped-key permission."}}
GRANT_403 = {"error": {"message": "Connected account is expired or revoked."}}


@pytest.fixture
def provider(monkeypatch):
    """Records the outgoing request instead of making it."""
    sent: dict = {}

    async def fake_call(self, method, path, *, json=None, params=None,
                        timeout=30, api=None):
        sent.update({"method": method, "path": path, "json": json})
        return 200, {"successful": True, "data": {"ok": True}}

    monkeypatch.setattr(ComposioProvider, "_call", fake_call)
    p = ComposioProvider()
    p._sent = sent          # type: ignore[attr-defined]
    return p


def _run(coro):
    return asyncio.run(coro)


def test_the_tool_slug_goes_in_the_path(provider):
    """The old shape put it in the body and got a 403 for its trouble."""
    _run(provider.execute("co-1", "gmail", "gmail-list-labels", {},
                          integration={"connection_id": "ca_1"}))
    assert provider._sent["path"] == "/tools/execute/GMAIL_LIST_LABELS"


def test_the_body_is_snake_case(provider):
    _run(provider.execute("co-1", "gmail", "gmail-list-labels", {"q": "x"},
                          integration={"connection_id": "ca_1"}))
    body = provider._sent["json"]
    assert set(body) == {"user_id", "connected_account_id", "arguments"}
    assert body["connected_account_id"] == "ca_1"
    assert body["user_id"] == "company_co-1"
    assert body["arguments"] == {"q": "x"}


def test_a_403_about_our_key_does_not_ask_them_to_reconnect():
    """The whole bug in one assertion. Reconnecting cannot fix our key, and offering it
    as the fix is what turned a one-line server problem into a lost day."""
    result = ComposioProvider()._to_result(403, KEY_403, "gmail", "GMAIL_SEND_EMAIL")
    assert result["success"] is False
    assert result["needs_reconnect"] is False
    assert "reconnecting will not change it" in result["error"].lower()


def test_a_403_about_their_grant_still_asks_them_to_reconnect():
    """The other half - narrowing this must not stop a genuinely expired grant asking."""
    result = ComposioProvider()._to_result(403, GRANT_403, "gmail", "GMAIL_SEND_EMAIL")
    assert result["needs_reconnect"] is True
    assert "reconnecting" in result["error"].lower()


def test_a_401_is_still_reported_as_our_problem():
    result = ComposioProvider()._to_result(401, {}, "gmail", "GMAIL_SEND_EMAIL")
    assert result.get("needs_reconnect") in (False, None)
    assert "server" in result["error"].lower()


def test_a_missing_connection_never_reaches_the_api(provider):
    _run(provider.execute("co-1", "gmail", "gmail-list-labels", {}, integration={}))
    assert provider._sent == {}


# ── The arguments, which had no translation at all ──────────────────────────────
#
# `actions.py` translates the SLUG per backend and always has. Nothing translated the
# ARGUMENTS: Pipedream had `_normalize_props`, Composio had nothing, so whatever a caller
# typed went to the API unchanged. Every call site in this product was written against
# Pipedream's names, so every Composio send carried Pipedream's spelling.

def _arguments(provider, props, action="gmail-send-email"):
    _run(provider.execute("co-1", "gmail", action, props,
                          integration={"connection_id": "ca_1"}))
    return provider._sent["json"]["arguments"]


def test_the_recipient_reaches_the_name_composio_declares(provider):
    assert _arguments(provider, {"to": "priya@northwind.co.uk"}) == {
        "recipient_email": "priya@northwind.co.uk"}


def test_the_from_address_is_sent(provider):
    """The whole point. Composio: "Use this to send from a verified alias configured in
    Gmail's 'Send mail as' settings. When not provided, the authenticated user's primary
    email address is used."

    Not passing it is not a missing feature - it is a reply going out from an address the
    customer never wrote to, with nothing anywhere saying so. Step 5 of the inbound flow
    exists solely to work this address out; dropping it here would make all of it
    decorative.
    """
    args = _arguments(provider, {"to": "priya@northwind.co.uk",
                                 "from_address": "agentra69@gmail.com"})
    assert args["from_email"] == "agentra69@gmail.com"


@pytest.mark.parametrize("spelling", ["from_address", "from_email", "from", "sender"])
def test_every_spelling_of_the_sender_arrives(provider, spelling):
    """Call sites were written years apart against two different vendors. A sender that
    only works when spelled one way is one that silently does not, three call sites over."""
    assert _arguments(provider, {"to": "a@b.com", spelling: "agentra69@gmail.com"}
                      )["from_email"] == "agentra69@gmail.com"


@pytest.mark.parametrize("props,expected", [
    ({"bodyType": "plain"}, False),
    ({"bodyType": "html"}, True),
    ({"is_html": True}, True),
    ({"html": True}, True),
])
def test_the_body_type_is_read_rather_than_dropped(provider, props, expected):
    """`bodyType` is Pipedream's, and is what every existing call site sends - the inbound
    reply, the outreach email, Alex's own prepare_tool_action. Composio has never had it,
    so it was being sent and ignored on every email while `is_html` went unset. Dropping it
    instead would send a caller's HTML as plain text, tags and all."""
    assert _arguments(provider, {"to": "a@b.com", "body": "x", **props}
                      )["is_html"] is expected


def test_no_body_type_at_all_leaves_it_to_composio(provider):
    """Composio defaults is_html to False. Asserting nothing is better than asserting a
    default we would then have to keep in step with theirs."""
    assert "is_html" not in _arguments(provider, {"to": "a@b.com", "body": "x"})


def test_a_single_cc_becomes_the_array_composio_expects(provider):
    """cc and bcc are arrays there and strings in every caller. A string where an array is
    declared is rejected by the API, and it is rejected at send time."""
    assert _arguments(provider, {"to": "a@b.com", "cc": "one@x.com, two@x.com"}
                      )["cc"] == ["one@x.com", "two@x.com"]
    assert _arguments(provider, {"to": "a@b.com", "cc": ["one@x.com"]})["cc"] == ["one@x.com"]


def test_an_unmapped_argument_is_passed_through_not_dropped(provider):
    """This map covers what we use, not everything Composio has. Dropping the rest looks
    safer and is not: it turns "nobody mapped that yet" into a call that succeeds while
    quietly doing less than the caller asked for."""
    assert _arguments(provider, {"to": "a@b.com", "thread_id": "t-1"}
                      )["thread_id"] == "t-1"


def test_a_provider_with_no_map_is_left_alone(provider):
    """Only gmail has one. Everything else must keep working exactly as before rather than
    passing through a half-written translation."""
    _run(provider.execute("co-1", "slack", "slack-send-message", {"channel": "#x"},
                          integration={"connection_id": "ca_1"}))
    assert provider._sent["json"]["arguments"] == {"channel": "#x"}
