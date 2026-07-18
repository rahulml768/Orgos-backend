"""
Direct Google OAuth for Google Ads — the one provider Pipedream cannot serve.

Google binds a developer token to a Google Cloud project and rejects it when the
OAuth client belongs to a different one (DEVELOPER_TOKEN_PROHIBITED). Pipedream's
OAuth client is theirs, so tokens issued through Connect can never be paired with
our developer token. This issues tokens from OUR client instead, which is the only
combination Google accepts.

Refresh tokens are stored per company on the integrations row; access tokens are
short-lived and kept in memory only.
"""

from __future__ import annotations

import time
from urllib.parse import urlencode

import httpx

from app.core.config import (
    GOOGLE_ADS_CLIENT_ID, GOOGLE_ADS_CLIENT_SECRET, GOOGLE_ADS_REDIRECT_URI,
)
from app.core.logger import get_logger
from app.repositories.integration_repository import IntegrationRepository

log = get_logger(__name__)

PROVIDER = "google_ads"
_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN = "https://oauth2.googleapis.com/token"
_SCOPE = "https://www.googleapis.com/auth/adwords"


class GoogleAdsOAuthService:

    def __init__(self):
        self._integrations = IntegrationRepository()
        # company_id -> (access_token, expires_at_epoch)
        self._access: dict[str, tuple[str, float]] = {}

    def configured(self) -> bool:
        return bool(GOOGLE_ADS_CLIENT_ID and GOOGLE_ADS_CLIENT_SECRET and GOOGLE_ADS_REDIRECT_URI)

    # ── consent ───────────────────────────────────────────────────────────────

    def authorize_url(self, company_id: str) -> str:
        return f"{_AUTH}?" + urlencode({
            "client_id": GOOGLE_ADS_CLIENT_ID,
            "redirect_uri": GOOGLE_ADS_REDIRECT_URI,
            "response_type": "code",
            "scope": _SCOPE,
            # offline + consent together are what actually return a refresh token;
            # without prompt=consent Google omits it on repeat authorisations and the
            # connection silently dies at the first token expiry.
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": company_id,
        })

    async def exchange_code(self, company_id: str, code: str) -> dict:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(_TOKEN, data={
                "code": code,
                "client_id": GOOGLE_ADS_CLIENT_ID,
                "client_secret": GOOGLE_ADS_CLIENT_SECRET,
                "redirect_uri": GOOGLE_ADS_REDIRECT_URI,
                "grant_type": "authorization_code",
            })
        body = r.json() if r.content else {}
        if r.status_code != 200 or not body.get("refresh_token"):
            err = body.get("error_description") or body.get("error") or r.text[:200]
            log.warning(f"google ads oauth exchange failed ({r.status_code}): {err}")
            return {"success": False, "error": err}

        self._integrations.merge_config(company_id, PROVIDER, {
            "auth_mode": "direct_oauth",
            "google_refresh_token": body["refresh_token"],
        })
        # merge_config leaves status alone for new rows; mark it usable.
        row = self._integrations.get_by_company_and_provider(company_id, PROVIDER) or {}
        self._integrations.upsert({
            "company_id": company_id, "provider": PROVIDER, "status": "connected",
            "config": row.get("config") or {},
            "connection_id": row.get("connection_id"),
        })
        self._access[company_id] = (body.get("access_token", ""),
                                    time.time() + float(body.get("expires_in", 3600)) - 60)
        return {"success": True}

    # ── tokens ────────────────────────────────────────────────────────────────

    def refresh_token_for(self, company_id: str) -> str | None:
        row = self._integrations.get_by_company_and_provider(company_id, PROVIDER) or {}
        return ((row.get("config") or {}).get("google_refresh_token")) or None

    async def access_token(self, company_id: str) -> str | None:
        cached = self._access.get(company_id)
        if cached and cached[1] > time.time():
            return cached[0]

        refresh = self.refresh_token_for(company_id)
        if not refresh:
            return None

        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(_TOKEN, data={
                "refresh_token": refresh,
                "client_id": GOOGLE_ADS_CLIENT_ID,
                "client_secret": GOOGLE_ADS_CLIENT_SECRET,
                "grant_type": "refresh_token",
            })
        body = r.json() if r.content else {}
        if r.status_code != 200 or not body.get("access_token"):
            # A revoked or expired refresh token is a disconnection, not a blip — say so
            # rather than letting every later call fail with an opaque 401.
            log.warning(f"google ads token refresh failed ({r.status_code}): "
                        f"{body.get('error_description') or body.get('error')}")
            return None

        token = body["access_token"]
        self._access[company_id] = (token, time.time() + float(body.get("expires_in", 3600)) - 60)
        return token
