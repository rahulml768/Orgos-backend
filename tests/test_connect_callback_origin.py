"""Where OAuth sends the browser back to.

Reported from the running product: connecting an integration from a Vercel preview sent
the browser back to the production domain after consent. The connection succeeded, but the
session lives in the starting origin's localStorage, so the user landed on a page with no
token - which presents as being signed out, one click after connecting.

The callback has to follow the origin the request came from. That makes it a redirect
target derived from an incoming header, so most of this file is about the narrowing: an
unchecked callback URL is an open redirect with an OAuth flow draped over it. The origin
is read from the `Origin` header - browser-set, not forgeable by page script - and then
checked against an allowlist anyway.

Unrecognised origins fall back rather than raising. A connect that returns to the wrong
tab is a nuisance; a connect that refuses to start is a dead product.
"""

import pytest

from app.core import config
from app.core.config import callback_url_for_origin


@pytest.fixture
def site(monkeypatch):
    """A known production host, so "ours" and "not ours" are both answerable."""
    monkeypatch.setattr(config, "FRONTEND_URL", "https://agentra.live")
    monkeypatch.setattr(config, "COMPOSIO_CALLBACK_URL", "https://agentra.live/integrations")
    return "https://agentra.live"


@pytest.mark.parametrize("origin,expected", [
    ("https://agentra.live", "https://agentra.live/integrations"),
    # The one that was reported.
    ("https://orgos-frontend-vbzf.vercel.app", "https://orgos-frontend-vbzf.vercel.app/integrations"),
    ("http://localhost:3000", "http://localhost:3000/integrations"),
    ("https://app.agentra.live", "https://app.agentra.live/integrations"),
    # Trailing slash is how a browser may send it; it must not double up.
    ("https://agentra.live/", "https://agentra.live/integrations"),
])
def test_a_connect_returns_to_where_it_started(site, origin, expected):
    assert callback_url_for_origin(origin) == expected


@pytest.mark.parametrize("origin", [
    "https://evil.com",
    # Ends with the site name but is a different domain - the reason the check is on a
    # leading dot rather than a bare endswith.
    "https://notagentra.live",
    "https://agentra.live.evil.com",
    "https://evil.com/?x=https://agentra.live",
    # Not a browsing scheme at all.
    "javascript:alert(1)",
    "file:///etc/passwd",
    "data:text/html,hi",
    "",
    "   ",
    "not a url",
])
def test_an_origin_we_do_not_recognise_falls_back(site, origin):
    """Falls back to the configured callback - never becomes the redirect target."""
    assert callback_url_for_origin(origin) == "https://agentra.live/integrations"


def test_the_origin_reaches_the_vendor_payload(monkeypatch):
    """The allowlist is worth nothing if the value never leaves the config module."""
    import asyncio

    from app.integrations import composio

    monkeypatch.setattr(config, "FRONTEND_URL", "https://agentra.live")
    seen: dict = {}

    async def fake_call(self, method, path, **kwargs):
        seen.update(kwargs.get("json") or {})
        return 200, {"redirect_url": "https://composio.dev/link/abc", "id": "ca_1"}

    monkeypatch.setattr(composio.ComposioProvider, "_call", fake_call)
    monkeypatch.setattr(composio.ComposioProvider, "auth_config_id",
                        lambda self, toolkit: _resolved("ac_1"))

    backend = composio.ComposioProvider()
    asyncio.run(backend.begin_connect(
        "co-1", "gmail", origin="https://orgos-frontend-vbzf.vercel.app"))

    assert seen.get("callback_url") == "https://orgos-frontend-vbzf.vercel.app/integrations"


def _resolved(value):
    import asyncio
    fut: asyncio.Future = asyncio.Future()
    fut.set_result(value)
    return fut
