"""Our own Google consent for Analytics and Search Console: who it connects, and what stays private."""

import asyncio

import httpx
import pytest

from app.services.analytics import analytics_reports_service as reports
from app.services.analytics import google_site_data_oauth_service as sd
from app.services.integrations import integration_service as svc


class _Repo:
    def __init__(self, rows=None):
        self.rows = {r["provider"]: r for r in rows or []}

    def get_by_company_and_provider(self, company_id, provider):
        return self.rows.get(provider)

    def get_by_company(self, company_id):
        return list(self.rows.values())

    def upsert(self, row):
        self.rows[row["provider"]] = {"id": row["provider"], **row}
        return self.rows[row["provider"]]

    def update(self, row_id, patch):
        self.rows[row_id].update(patch)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(sd, "GOOGLE_SITE_DATA_CLIENT_ID", "cid")
    monkeypatch.setattr(sd, "GOOGLE_SITE_DATA_CLIENT_SECRET", "a-secret-long-enough-for-hs256-signing")
    monkeypatch.setattr(sd, "GOOGLE_SITE_DATA_REDIRECT_URI", "https://api.example.com/api/v1/integrations/google-site-data/callback")
    sd._access.clear()


def _service(repo):
    s = sd.GoogleSiteDataOAuthService()
    s._integrations = repo
    return s


def _google(monkeypatch, status, body):
    class Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, data=None):
            return httpx.Response(status, json=body)
    monkeypatch.setattr(sd.httpx, "AsyncClient", Client)


def test_state_is_bound_to_the_browser_that_started_it(on):
    s = _service(_Repo())
    url, verifier = s.begin_authorization("c1")
    state = httpx.URL(url).params["state"]
    assert "analytics.readonly" in url and "webmasters.readonly" in url
    assert s.validate_state(state, verifier) == "c1"
    with pytest.raises(ValueError):
        s.validate_state(state, "another-browser")
    with pytest.raises(ValueError):
        s.validate_state("not-a-token", verifier)


def test_only_the_products_google_granted_are_saved_as_connected(on, monkeypatch):
    repo = _Repo()
    _google(monkeypatch, 200, {"access_token": "a", "refresh_token": "r",
                               "scope": "openid " + sd.SCOPES["google_search_console"]})
    out = asyncio.run(_service(repo).exchange_code("c1", "code", code_verifier="v"))
    assert out == {"success": True, "connected": ["google_search_console"]}
    assert list(repo.rows) == ["google_search_console"]
    assert sd.is_direct(repo.rows["google_search_console"])

    _google(monkeypatch, 200, {"access_token": "a", "refresh_token": "r", "scope": "openid"})
    assert not asyncio.run(_service(_Repo()).exchange_code("c1", "code", code_verifier="v"))["success"]


def test_a_revoked_grant_disconnects_and_a_network_blip_does_not(on, monkeypatch):
    row = {"id": "google_analytics", "provider": "google_analytics", "status": "connected",
           "config": {"auth_mode": "direct_oauth", "google_refresh_token": "r"}}
    repo = _Repo([dict(row)])
    _google(monkeypatch, 500, {})
    assert asyncio.run(_service(repo).access_token("c1", "google_analytics")) is None
    assert repo.rows["google_analytics"]["status"] == "connected"
    _google(monkeypatch, 400, {"error": "invalid_grant"})
    assert asyncio.run(_service(repo).access_token("c1", "google_analytics")) is None
    assert repo.rows["google_analytics"]["status"] == "disconnected"


def test_reports_call_google_directly_for_our_own_connection(on, monkeypatch):
    calls = []

    class Client:
        async def request(self, method, url, **kw):
            calls.append((method, url, kw["headers"]["Authorization"]))
            return httpx.Response(200, json={"siteEntry": []})

    async def token(self, company_id, provider):
        return "google-token" if (company_id, provider) == ("c1", "google_search_console") else None

    monkeypatch.setattr(sd.GoogleSiteDataOAuthService, "access_token", token)
    r = reports.AnalyticsReportsService.__new__(reports.AnalyticsReportsService)
    assert asyncio.run(r._token(None, reports._DIRECT)) == ""          # no Pipedream call
    status, body = asyncio.run(r._proxy(Client(), "", reports._DIRECT, "c1|google_search_console",
                                        "GET", "https://www.googleapis.com/webmasters/v3/sites"))
    assert status == 200 and calls == [("GET", "https://www.googleapis.com/webmasters/v3/sites", "Bearer google-token")]
    status, _ = asyncio.run(r._proxy(Client(), "", reports._DIRECT, "c2|google_analytics", "GET", "https://x"))
    assert status == 401


def test_connect_uses_our_consent_only_once_it_is_switched_on(monkeypatch):
    s = svc.IntegrationService.__new__(svc.IntegrationService)
    monkeypatch.setattr(sd, "configured", lambda: True)
    out = asyncio.run(s.begin_connect("c1", "google_analytics"))
    assert out == {"backend": "own", "own_path": "google-site-data", "provider": "google_analytics"}


def test_stored_credentials_never_reach_the_browser():
    s = svc.IntegrationService.__new__(svc.IntegrationService)
    s._repo = _Repo([{"provider": "google_ads", "status": "connected",
                      "config": {"auth_mode": "direct_oauth", "google_refresh_token": "SECRET",
                                 "access_token": "x", "client_secret": "y",
                                 "action_permissions": {"a": True}, "needs_reconnect": False}}])
    config = s.get_company_integrations("c1")[0]["config"]
    assert config == {"auth_mode": "direct_oauth", "action_permissions": {"a": True}, "needs_reconnect": False}
