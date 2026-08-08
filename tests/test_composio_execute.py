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
