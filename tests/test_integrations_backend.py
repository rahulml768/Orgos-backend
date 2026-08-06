"""Two integrations backends, one contract.

Almost everything here is about ONE rule, because everything else is recoverable and this
isn't: a workspace already connected through Pipedream must keep running on Pipedream, no
matter what the server's default becomes. Its stored account id means nothing to Composio,
so getting this wrong doesn't degrade a workspace - it breaks one that was working, at the
moment somebody edited an env var, with no obvious link between cause and symptom.

The rest covers the seam being real: capabilities translating both ways, an unmapped one
refusing loudly instead of guessing a slug, and Composio's answers arriving in the exact
result shape a dozen call sites already branch on.
"""

import asyncio

import pytest

from app.integrations import actions, registry
from app.integrations.composio import ComposioProvider
from app.integrations.pipedream import PipedreamProvider


# ── Which backend runs a call ────────────────────────────────────────────────

def test_a_connection_keeps_the_backend_it_was_made_with(monkeypatch):
    """The rule the whole migration rests on. Flipping the default must not re-point a
    live connection at a vendor that has never seen its account id."""
    monkeypatch.setattr("app.integrations.registry.INTEGRATIONS_BACKEND", "composio")
    row = {"config": {registry.BACKEND_KEY: "pipedream"}}
    assert registry.backend_for(row) == "pipedream"


def test_a_row_with_no_marker_is_pipedream(monkeypatch):
    """Every row written before this existed was Pipedream - it was the only thing there
    was. Treating a missing marker as "today's default" would silently move every legacy
    workspace the moment the default changed."""
    monkeypatch.setattr("app.integrations.registry.INTEGRATIONS_BACKEND", "composio")
    assert registry.backend_for({"config": {}}) == "pipedream"
    assert registry.backend_for({}) == "pipedream"
    assert registry.backend_for(None) == "pipedream"


#: Long enough to pass the plausibility check - a real project key, not a placeholder.
REAL_KEY = "ak_" + "x" * 32


def test_the_default_only_applies_to_new_connections(monkeypatch):
    monkeypatch.setattr("app.integrations.registry.INTEGRATIONS_BACKEND", "composio")
    monkeypatch.setattr("app.integrations.composio.COMPOSIO_API_KEY", REAL_KEY)
    assert registry.default_backend() == "composio"


def test_a_placeholder_key_counts_as_not_configured(monkeypatch):
    """The exact .env this shipped into: INTEGRATIONS_BACKEND=composio next to
    COMPOSIO_API_KEY=... - three literal dots, which is truthy. Without this, Composio
    reported itself ready, won the default, and every NEW connection a founder made was
    routed to a vendor that would reject it, while Pipedream sat there working."""
    monkeypatch.setattr("app.integrations.registry.INTEGRATIONS_BACKEND", "composio")
    monkeypatch.setattr("app.integrations.composio.COMPOSIO_API_KEY", "...")
    monkeypatch.setattr("app.integrations.pipedream.PIPEDREAM_CLIENT_ID", "id")
    monkeypatch.setattr("app.integrations.pipedream.PIPEDREAM_CLIENT_SECRET", "s")
    monkeypatch.setattr("app.integrations.pipedream.PIPEDREAM_PROJECT_ID", "p")

    assert ComposioProvider().configured() is False
    assert registry.default_backend() == "pipedream"


def test_an_unconfigured_default_falls_back_rather_than_breaking(monkeypatch):
    """A deployment naming a backend it has no keys for should keep working on the one it
    has. The alternative is every integration in the product failing at once."""
    monkeypatch.setattr("app.integrations.registry.INTEGRATIONS_BACKEND", "composio")
    monkeypatch.setattr("app.integrations.composio.COMPOSIO_API_KEY", "")
    monkeypatch.setattr("app.integrations.pipedream.PIPEDREAM_CLIENT_ID", "id")
    monkeypatch.setattr("app.integrations.pipedream.PIPEDREAM_CLIENT_SECRET", "s")
    monkeypatch.setattr("app.integrations.pipedream.PIPEDREAM_PROJECT_ID", "p")
    assert registry.default_backend() == "pipedream"


def test_an_unknown_backend_name_never_returns_none():
    assert registry.get("nonsense").name == "pipedream"


# ── Capabilities: our names, their ids ───────────────────────────────────────

def test_a_capability_becomes_each_vendors_own_id():
    assert actions.resolve("email.send", "pipedream") == "gmail-send-email"
    assert actions.resolve("email.send", "composio") == "GMAIL_SEND_EMAIL"


def test_a_pipedream_id_passes_through_on_pipedream():
    """What keeps every existing call site working untouched."""
    assert actions.resolve("gmail-send-email", "pipedream") == "gmail-send-email"
    assert actions.resolve("google_ads-pause-campaign", "pipedream") == "google_ads-pause-campaign"


def test_a_pipedream_id_is_translated_for_composio():
    """The migration bridge. 175 call sites spell their action the Pipedream way, and
    rewriting all of them before Composio could run anything would make the switch one
    enormous change instead of a gradual one."""
    assert actions.resolve("gmail-send-email", "composio") == "GMAIL_SEND_EMAIL"
    assert actions.resolve("zoom-create-meeting", "composio") == "ZOOM_CREATE_A_MEETING"
    assert actions.resolve("notion-create-page", "composio") == "NOTION_CREATE_NOTION_PAGE"


def test_a_composio_slug_passes_through_on_composio():
    assert actions.resolve("GMAIL_SEND_EMAIL", "composio") == "GMAIL_SEND_EMAIL"


def test_a_composio_slug_is_meaningless_to_pipedream():
    """The shapes never collide - SCREAMING_SNAKE against lower-kebab - so sending one
    vendor's spelling to the other is a mistake that can be caught rather than forwarded."""
    assert actions.resolve("GMAIL_SEND_EMAIL", "pipedream") is None


def test_an_action_composio_cannot_do_fails_rather_than_guessing():
    """Composio's `tiktok` toolkit is content only - nine tools, all videos - and no TikTok
    Ads toolkit exists under any name tried. Anything here keeps a Pipedream connection or
    loses the feature; a guessed slug would just fail later and less clearly."""
    assert actions.resolve("tiktok-list-campaigns", "composio") is None
    assert "tiktok-list-campaigns" in actions.NO_COMPOSIO_EQUIVALENT


def test_an_action_whose_arguments_differ_is_not_silently_renamed():
    """Composio CAN pause a Google Ads campaign, but MUTATE_CAMPAIGNS takes an operations
    array where Pipedream took a campaign id. Mapping the name alone would send the right
    tool the wrong body - and find out at the moment somebody pauses a live campaign."""
    assert actions.resolve("google_ads-pause-campaign", "composio") is None
    assert actions.NEEDS_PROP_TRANSLATION["google_ads-pause-campaign"] == "GOOGLEADS_MUTATE_CAMPAIGNS"


def test_the_deprecated_sheets_tool_is_not_used():
    """Composio labels BATCH_UPDATE '(Deprecated)', and it changes spreadsheet structure
    rather than appending values - it was the first mapping written here and it was wrong."""
    for cap in ("sheet.append_row", "sheet.append_rows"):
        assert actions.CAPABILITIES[cap]["composio"] == "GOOGLESHEETS_SPREADSHEETS_VALUES_APPEND"


def test_an_unmapped_capability_returns_nothing_rather_than_a_guess():
    """`x.y` → `X_Y` is a tempting three-line transform and wrong often enough to be
    dangerous - a guessed slug fails as "tool not found" the moment a founder presses
    send."""
    assert actions.resolve("invoice.void", "composio") is None


def test_an_unmapped_capability_fails_with_something_readable():
    result = asyncio.run(ComposioProvider().execute(
        "c1", "gmail", "invoice.void", {}, integration={"connection_id": "ca_1"}))
    assert result["success"] is False
    assert "isn’t wired up" in result["error"]


def test_the_vendors_disagree_on_app_names_too():
    assert actions.toolkit("google_calendar", "composio") == "googlecalendar"
    assert actions.toolkit("google_calendar", "pipedream") == "google_calendar"
    # Pipedream's own table is still the fullest source for its side.
    assert actions.toolkit("meta_ads", "pipedream") == "facebook_developer_app"


def test_what_the_agents_believe_exists_is_not_a_pipedream_question():
    """This used to be answered by importing Pipedream's prop table into agents/base.py,
    so a second backend would have quietly narrowed what Alex thought was connectable."""
    providers = actions.known_providers()
    assert {"gmail", "slack", "google_calendar"} <= providers


# ── Composio results land in the shape callers already branch on ─────────────

def _composio(monkeypatch, status, body):
    provider = ComposioProvider()

    async def fake_call(method, path, *, json=None, params=None, timeout=30, api=None):
        return status, body

    monkeypatch.setattr(provider, "_call", fake_call)
    return provider


def test_a_successful_call_reports_success(monkeypatch):
    p = _composio(monkeypatch, 200, {"successful": True,
                                     "data": {"id": "m1", "url": "https://mail/x"}})
    r = asyncio.run(p.execute("c1", "gmail", "email.send", {"to": "a@b.c"},
                              integration={"connection_id": "ca_1"}))
    assert r["success"] is True
    assert r["link"] == "https://mail/x"


def test_a_200_that_says_it_failed_is_a_failure(monkeypatch):
    """Composio forwards the upstream app's own outcome in the body, so an expired scope
    arrives as HTTP 200. Trusting the status code would report a send that never happened."""
    p = _composio(monkeypatch, 200, {"successful": False, "error": "insufficient scope"})
    r = asyncio.run(p.execute("c1", "gmail", "email.send", {}, integration={"connection_id": "ca_1"}))
    assert r["success"] is False
    assert "insufficient scope" in r["error"]


def test_a_rejected_user_grant_asks_them_to_reconnect(monkeypatch):
    p = _composio(monkeypatch, 403, {"error": "grant revoked"})
    r = asyncio.run(p.execute("c1", "gmail", "email.send", {}, integration={"connection_id": "ca_1"}))
    assert r["needs_reconnect"] is True
    assert r["provider"] == "gmail"


def test_our_own_bad_key_does_not_tell_them_to_reconnect(monkeypatch):
    """401 is OUR key, 403 is their grant. Sending a founder to re-authorise Gmail because
    the server's API key is wrong asks them to do something that cannot possibly help."""
    p = _composio(monkeypatch, 401, {"error": "invalid api key"})
    r = asyncio.run(p.execute("c1", "gmail", "email.send", {}, integration={"connection_id": "ca_1"}))
    assert r["success"] is False
    assert r["needs_reconnect"] is False


def test_a_missing_connection_is_a_reconnect_not_a_crash(monkeypatch):
    p = _composio(monkeypatch, 200, {})
    r = asyncio.run(p.execute("c1", "gmail", "email.send", {}, integration={}))
    assert r["needs_reconnect"] is True


def test_composio_being_unreachable_never_raises(monkeypatch):
    """Every failure has to arrive as a result an agent can read out, not an exception
    thrown up through a workflow."""
    p = _composio(monkeypatch, 0, {"error": "connection refused"})
    r = asyncio.run(p.execute("c1", "gmail", "email.send", {}, integration={"connection_id": "ca_1"}))
    assert r["success"] is False


def test_connecting_an_unconfigured_toolkit_says_what_is_missing(monkeypatch):
    """Without an auth config Composio rejects the request and the founder sees a broken
    redirect. Better to refuse before sending them anywhere."""
    from app.core.exceptions import AppException
    monkeypatch.setattr("app.integrations.composio.COMPOSIO_AUTH_CONFIGS", {})
    p = _composio(monkeypatch, 200, {"items": []})
    with pytest.raises(AppException) as e:
        asyncio.run(p.begin_connect("c1", "gmail"))
    assert "auth config" in str(e.value.message).lower()


# ── Auth configs are discovered, not hand-listed ─────────────────────────────

def test_auth_configs_are_discovered_from_composio(monkeypatch):
    """Making somebody copy each ac_… into an env var is asking them to maintain a second
    copy of a list Composio already has - and it turns every new app into a deploy."""
    monkeypatch.setattr("app.integrations.composio.COMPOSIO_AUTH_CONFIGS", {})
    p = _composio(monkeypatch, 200, {"items": [
        {"id": "ac_gmail", "status": "ENABLED", "toolkit": {"slug": "gmail"}},
        {"id": "ac_slack", "status": "ENABLED", "toolkit": {"slug": "slack"}},
    ]})
    assert asyncio.run(p.auth_config_id("gmail")) == "ac_gmail"
    assert asyncio.run(p.auth_config_id("slack")) == "ac_slack"


def test_a_disabled_config_is_not_used(monkeypatch):
    """Disabled configs are visible but unusable. Sending a founder into one produces a
    failure that looks like our bug."""
    monkeypatch.setattr("app.integrations.composio.COMPOSIO_AUTH_CONFIGS", {})
    p = _composio(monkeypatch, 200, {"items": [
        {"id": "ac_off", "status": "DISABLED", "toolkit": {"slug": "gmail"}},
    ]})
    assert asyncio.run(p.auth_config_id("gmail")) is None


def test_the_connect_link_is_read_from_the_real_response_shape(monkeypatch):
    """The shape below is what Composio actually returns from /connected_accounts/link -
    confirmed live, after the documented endpoint (POST /connected_accounts on v3.1)
    turned out to refuse Composio-managed OAuth configs entirely."""
    monkeypatch.setattr("app.integrations.composio.COMPOSIO_AUTH_CONFIGS",
                        {"gmail": "ac_1"})
    p = _composio(monkeypatch, 201, {
        "link_token": "lk_abc",
        "redirect_url": "https://connect.composio.dev/link/lk_abc",
        "expires_at": "2026-08-06T10:21:11.400Z",
        "connected_account_id": "ca_xyz",
    })
    out = asyncio.run(p.begin_connect("c1", "gmail"))

    assert out["redirect_url"] == "https://connect.composio.dev/link/lk_abc"
    assert out["connection_id"] == "ca_xyz"
    # Short-lived, so a UI can say so instead of letting someone open a dead page later.
    assert out["expires_at"] == "2026-08-06T10:21:11.400Z"
    assert out["backend"] == "composio"


def test_an_env_pin_beats_discovery(monkeypatch):
    """The one case discovery cannot decide: two enabled configs for one toolkit, where
    only a human knows which this deployment should use."""
    monkeypatch.setattr("app.integrations.composio.COMPOSIO_AUTH_CONFIGS",
                        {"gmail": "ac_pinned"})
    p = _composio(monkeypatch, 200, {"items": [
        {"id": "ac_discovered", "status": "ENABLED", "toolkit": {"slug": "gmail"}},
    ]})
    assert asyncio.run(p.auth_config_id("gmail")) == "ac_pinned"


# ── The contract itself ──────────────────────────────────────────────────────

def test_both_backends_satisfy_the_same_contract():
    for provider in (PipedreamProvider(), ComposioProvider()):
        assert provider.name
        for method in ("configured", "begin_connect", "list_actions", "execute"):
            assert callable(getattr(provider, method))
