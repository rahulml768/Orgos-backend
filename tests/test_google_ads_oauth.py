"""Google Ads consent, browser binding and token lifecycle; no network or DB."""

import asyncio
import hashlib
import time
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import integration_controller as controller
from app.core.dependencies import get_current_user_with_session
from app.services.analytics import google_ads_oauth_service as oauth


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setattr(oauth, "GOOGLE_ADS_CLIENT_ID", "test-client")
    monkeypatch.setattr(oauth, "GOOGLE_ADS_CLIENT_SECRET", "test-secret-that-is-at-least-32-bytes-long")
    monkeypatch.setattr(oauth, "GOOGLE_ADS_REDIRECT_URI", "https://testserver/integrations/google-ads/callback")
    monkeypatch.setattr(oauth, "COOKIE_PATH", "/integrations/google-ads")
    monkeypatch.setattr(oauth, "COOKIE_SECURE", True)
    monkeypatch.setattr(oauth, "COOKIE_SAMESITE", "none")
    repo = MagicMock()
    repo.get_by_company_and_provider.return_value = {
        "id": "row-1", "account_ref": "primary-account", "status": "connected",
        "config": {"google_refresh_token": "refresh-1", "customer_id": "123", "needs_reconnect": True},
    }
    monkeypatch.setattr(oauth, "IntegrationRepository", lambda: repo)
    app = FastAPI()
    app.include_router(controller.router)
    app.dependency_overrides[get_current_user_with_session] = lambda: {
        "user_id": "user-1", "session": {"active_company_id": "company-1"},
    }
    return oauth.GoogleAdsOAuthService(), repo, TestClient(app, base_url="https://testserver")


def start(client):
    response = client.get("/integrations/google-ads/authorize")
    assert response.status_code == 200
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "Secure" in response.headers["set-cookie"]
    assert "SameSite=none" in response.headers["set-cookie"]
    assert response.headers["cache-control"] == "no-store"
    return parse_qs(urlsplit(response.json()["data"]["authorize_url"]).query)


def test_consent_callback_binds_workspace_browser_and_pkce(setup, monkeypatch):
    svc, repo, client = setup
    query = start(client)
    verifier = client.cookies.get(oauth.STATE_COOKIE)
    assert query["code_challenge"] == [svc._challenge(verifier)]
    assert query["code_challenge_method"] == ["S256"]
    exchange = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(oauth.GoogleAdsOAuthService, "exchange_code", exchange)
    response = client.get("/integrations/google-ads/callback", params={
        "state": query["state"][0], "code": "google-code",
    })
    assert response.status_code == 200
    exchange.assert_awaited_once_with("company-1", "google-code", code_verifier=verifier)
    assert client.cookies.get(oauth.STATE_COOKIE) is None
    # Replaying the URL from browser history cannot reuse the consumed binding.
    assert client.get(response.url).status_code == 400
    assert exchange.await_count == 1


@pytest.mark.parametrize("attack", ["raw-company", "tamper", "missing-cookie", "other-browser", "expired", "wrong-purpose"])
def test_invalid_callback_never_exchanges_or_writes(setup, monkeypatch, attack):
    svc, repo, client = setup
    query = start(client)
    state = query["state"][0]
    if attack == "raw-company":
        state = "company-2"
    elif attack == "tamper":
        claims = jwt.decode(state, options={"verify_signature": False})
        claims["sub"] = "company-2"
        state = jwt.encode(claims, "attacker-secret-that-is-at-least-32-bytes", algorithm="HS256")
    elif attack == "missing-cookie":
        client.cookies.clear()
    elif attack == "other-browser":
        state = start(client)["state"][0]
        start(client)  # another consent generates a different browser verifier
    elif attack == "expired":
        claims = jwt.decode(state, options={"verify_signature": False})
        claims["exp"] = int(time.time()) - 1
        state = jwt.encode(claims, oauth.GOOGLE_ADS_CLIENT_SECRET, algorithm="HS256")
    else:
        state = svc._sign("company-1", "google_ads_start")
    exchange = AsyncMock()
    monkeypatch.setattr(oauth.GoogleAdsOAuthService, "exchange_code", exchange)
    response = client.get("/integrations/google-ads/callback", params={"state": state, "code": "code"})
    assert response.status_code == 400
    exchange.assert_not_awaited()
    repo.upsert.assert_not_called()


def test_error_callback_escapes_html_and_clears_cookie(setup, monkeypatch):
    _, _, client = setup
    query = start(client)
    exchange = AsyncMock()
    monkeypatch.setattr(oauth.GoogleAdsOAuthService, "exchange_code", exchange)
    response = client.get("/integrations/google-ads/callback", params={
        "state": query["state"][0], "error": "<script>alert(1)</script>",
    })
    assert response.status_code == 400
    assert "<script>" not in response.text
    assert "&lt;script&gt;" in response.text
    assert "default-src 'none'" in response.headers["content-security-policy"]
    assert client.cookies.get(oauth.STATE_COOKIE) is None
    exchange.assert_not_awaited()


def token_response(monkeypatch, response=None, error=None):
    client = AsyncMock()
    client.post = AsyncMock(return_value=response, side_effect=error)
    context = AsyncMock()
    context.__aenter__.return_value = client
    monkeypatch.setattr(oauth.httpx, "AsyncClient", lambda **kw: context)
    return client.post


def test_exchange_saves_one_account_and_preserves_settings(setup, monkeypatch):
    svc, repo, _ = setup
    post = token_response(monkeypatch, httpx.Response(200, json={
        "refresh_token": "new-refresh", "access_token": "new-access", "scope": oauth._SCOPE,
    }))
    result = asyncio.run(svc.exchange_code("company-1", "code", code_verifier="verifier"))
    assert result["success"]
    assert post.await_args.kwargs["data"]["code_verifier"] == "verifier"
    repo.upsert.assert_called_once()
    saved = repo.upsert.call_args.args[0]
    assert saved["account_ref"] == "primary-account"
    assert saved["config"]["customer_id"] == "123"
    assert saved["config"]["google_refresh_token"] == "new-refresh"
    assert saved["config"]["needs_reconnect"] is False
    assert saved["status"] == "connected"


@pytest.mark.parametrize("response", [
    httpx.Response(502, text="not JSON"),
    httpx.Response(200, json=[]),
    httpx.Response(400, json={"error": "invalid_grant"}),
    httpx.Response(200, json={"access_token": "access"}),
    httpx.Response(200, json={"access_token": "access", "refresh_token": "refresh", "scope": "email"}),
])
def test_bad_exchange_does_not_overwrite_connection(setup, monkeypatch, response):
    svc, repo, _ = setup
    token_response(monkeypatch, response)
    result = asyncio.run(svc.exchange_code("company-1", "code", code_verifier="verifier"))
    assert result["success"] is False
    repo.upsert.assert_not_called()


def test_disconnect_blocks_cached_token(setup, monkeypatch):
    svc, repo, _ = setup
    svc._access["company-1"] = ("cached", time.time() + 1000, hashlib.sha256(b"refresh-1").hexdigest())
    repo.get_by_company_and_provider.return_value["status"] = "disconnected"
    post = token_response(monkeypatch)
    assert asyncio.run(svc.access_token("company-1")) is None
    post.assert_not_awaited()
    assert not svc._access


def test_reconnect_invalidates_old_cached_token(setup, monkeypatch):
    svc, _, _ = setup
    svc._access["company-1"] = ("old-access", time.time() + 1000, "old-fingerprint")
    post = token_response(monkeypatch, httpx.Response(200, json={"access_token": "new-access", "expires_in": 3600}))
    assert asyncio.run(svc.access_token("company-1")) == "new-access"
    assert asyncio.run(svc.access_token("company-1")) == "new-access"
    assert post.await_count == 1


def test_revoked_grant_marks_connection_for_reconnect(setup, monkeypatch):
    svc, repo, _ = setup
    token_response(monkeypatch, httpx.Response(400, json={"error": "invalid_grant"}))
    assert asyncio.run(svc.access_token("company-1")) is None
    patch = repo.update.call_args.args[1]
    assert patch["status"] == "disconnected"
    assert patch["config"]["needs_reconnect"] is True


def test_network_failure_does_not_disconnect_account(setup, monkeypatch):
    svc, repo, _ = setup
    token_response(monkeypatch, error=httpx.ConnectError("unavailable"))
    assert asyncio.run(svc.access_token("company-1")) is None
    repo.update.assert_not_called()
    assert not asyncio.run(svc.exchange_code("company-1", "code", code_verifier="v"))["success"]
    repo.upsert.assert_not_called()


def test_failed_save_is_not_reported_as_connected(setup, monkeypatch):
    svc, repo, _ = setup
    repo.upsert.return_value = None
    token_response(monkeypatch, httpx.Response(200, json={
        "access_token": "access", "refresh_token": "refresh",
    }))
    assert not asyncio.run(svc.exchange_code("co", "code", code_verifier="v"))["success"]
    assert not svc._access


def test_state_rejects_wrong_purpose_and_expiry(setup):
    svc, _, _ = setup
    for state in [svc._sign("co", "another_provider"),
                  svc._sign("co", "google_ads_callback", exp=int(time.time()) - 1)]:
        with pytest.raises(ValueError):
            svc.validate_state(state, "verifier")
