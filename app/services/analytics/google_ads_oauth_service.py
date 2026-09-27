"""
Direct Google OAuth for Google Ads - the one provider Pipedream cannot serve.

Google binds a developer token to a Google Cloud project and rejects it when the
OAuth client belongs to a different one (DEVELOPER_TOKEN_PROHIBITED). Pipedream's
OAuth client is theirs, so tokens issued through Connect can never be paired with
our developer token. This issues tokens from OUR client instead, which is the only
combination Google accepts.

Refresh tokens are stored per company on the integrations row; access tokens are
short-lived and kept in memory only.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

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
STATE_TTL = 600
STATE_COOKIE = "google_ads_oauth"
# Match the configured callback path, including deployments with a URL prefix.
COOKIE_PATH = urlsplit(GOOGLE_ADS_REDIRECT_URI).path.rsplit("/", 1)[0]
COOKIE_SECURE = urlsplit(GOOGLE_ADS_REDIRECT_URI).scheme == "https"
COOKIE_SAMESITE = "none" if COOKIE_SECURE else "lax"


class GoogleAdsOAuthService:

    def __init__(self):
        self._integrations = IntegrationRepository()
        # company_id -> (access_token, expires_at_epoch, refresh_token_fingerprint)
        self._access: dict[str, tuple[str, float, str]] = {}

    def configured(self) -> bool:
        return bool(GOOGLE_ADS_CLIENT_ID and GOOGLE_ADS_CLIENT_SECRET and GOOGLE_ADS_REDIRECT_URI)

    # ── consent ───────────────────────────────────────────────────────────────

    @staticmethod
    def _sign(company_id: str, audience: str, **claims) -> str:
        now = int(time.time())
        return jwt.encode({"sub": company_id, "aud": audience, "iat": now,
                           "exp": now + STATE_TTL, **claims},
                          GOOGLE_ADS_CLIENT_SECRET, algorithm="HS256")

    @staticmethod
    def _decode(token: str, audience: str) -> dict:
        try:
            if not GOOGLE_ADS_CLIENT_SECRET:
                raise ValueError("OAuth is not configured")
            claims = jwt.decode(token, GOOGLE_ADS_CLIENT_SECRET, algorithms=["HS256"],
                                audience=audience,
                                options={"require": ["sub", "aud", "iat", "exp"]})
            if not isinstance(claims["sub"], str) or not claims["sub"]:
                raise ValueError("Missing workspace")
            return claims
        except (jwt.InvalidTokenError, ValueError, TypeError) as exc:
            raise ValueError("Invalid or expired connection request. Start again from Integrations.") from exc

    @staticmethod
    def _challenge(verifier: str) -> str:
        return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    def begin_authorization(self, company_id: str) -> tuple[str, str]:
        # Only the authenticated authorize endpoint issues this browser binding.
        # A public redirect that sets it would make a forwarded login link usable
        # by somebody other than the user who chose the workspace.
        verifier = secrets.token_urlsafe(48)
        challenge = self._challenge(verifier)
        state = self._sign(company_id, "google_ads_callback", nonce=challenge)
        url = f"{_AUTH}?" + urlencode({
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
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        return url, verifier

    def validate_state(self, state: str, verifier: str) -> str:
        claims = self._decode(state, "google_ads_callback")
        nonce = claims.get("nonce")
        if (not verifier or not isinstance(nonce, str)
                or not hmac.compare_digest(nonce, self._challenge(verifier))):
            raise ValueError("Connection request belongs to another browser. Start again from Integrations.")
        return claims["sub"]

    async def exchange_code(self, company_id: str, code: str, *, code_verifier: str) -> dict:
        try:
            async with httpx.AsyncClient(timeout=30) as c:
                r = await c.post(_TOKEN, data={
                    "code": code,
                    "client_id": GOOGLE_ADS_CLIENT_ID,
                    "client_secret": GOOGLE_ADS_CLIENT_SECRET,
                    "redirect_uri": GOOGLE_ADS_REDIRECT_URI,
                    "grant_type": "authorization_code",
                    "code_verifier": code_verifier,
                })
            body = r.json() if r.content else {}
        except (httpx.HTTPError, ValueError):
            return {"success": False, "error": "Could not reach Google. Please start the connection again."}
        if (r.status_code != 200 or not isinstance(body, dict)
                or not body.get("refresh_token") or not body.get("access_token")):
            return {"success": False, "error": "Google did not complete authorization. Please reconnect and grant Ads access."}
        if "scope" in body and _SCOPE not in str(body["scope"]).split():
            return {"success": False, "error": "Google Ads access was not granted. Please reconnect and allow Ads access."}

        row = self._integrations.get_by_company_and_provider(company_id, PROVIDER) or {}
        config = {**(row.get("config") or {}),
            "auth_mode": "direct_oauth",
            "google_refresh_token": body["refresh_token"],
            "needs_reconnect": False, "reconnect_reason": None,
        }
        saved = self._integrations.upsert({
            "company_id": company_id, "provider": PROVIDER, "status": "connected",
            "account_ref": row.get("account_ref") or "",
            "config": config, "connection_id": None,
        })
        if not saved:
            return {"success": False, "error": "Could not save the connection. Please try again."}
        self._access.pop(company_id, None)
        return {"success": True}

    # ── tokens ────────────────────────────────────────────────────────────────

    def refresh_token_for(self, company_id: str) -> str | None:
        row = self._integrations.get_by_company_and_provider(company_id, PROVIDER) or {}
        if row.get("status") != "connected":
            return None
        return ((row.get("config") or {}).get("google_refresh_token")) or None

    async def access_token(self, company_id: str) -> str | None:
        # Check persisted consent before using even a cached access token: another
        # request/worker may have disconnected or reconnected this workspace.
        refresh = self.refresh_token_for(company_id)
        if not refresh:
            self._access.pop(company_id, None)
            return None
        fingerprint = hashlib.sha256(refresh.encode()).hexdigest()
        cached = self._access.get(company_id)
        if cached and cached[1] > time.time() and cached[2] == fingerprint:
            return cached[0]

        try:
            async with httpx.AsyncClient(timeout=30) as c:
                r = await c.post(_TOKEN, data={
                    "refresh_token": refresh,
                    "client_id": GOOGLE_ADS_CLIENT_ID,
                    "client_secret": GOOGLE_ADS_CLIENT_SECRET,
                    "grant_type": "refresh_token",
                })
            body = r.json() if r.content else {}
        except (httpx.HTTPError, ValueError):
            return None
        if r.status_code != 200 or not isinstance(body, dict) or not body.get("access_token"):
            self._access.pop(company_id, None)
            # Network/server failures are temporary; only a rejected grant revokes
            # the connection. Do not persist Google's raw response or credentials.
            if isinstance(body, dict) and body.get("error") == "invalid_grant":
                row = self._integrations.get_by_company_and_provider(company_id, PROVIDER) or {}
                if row.get("id") and (row.get("config") or {}).get("google_refresh_token") == refresh:
                    self._integrations.update(row["id"], {
                        "status": "disconnected",
                        "config": {**(row.get("config") or {}), "needs_reconnect": True,
                                   "reconnect_reason": "Google authorization expired or was revoked. Reconnect Google Ads."},
                    })
            return None

        token = body["access_token"]
        try:
            ttl = max(0, float(body.get("expires_in", 3600)) - 60)
        except (TypeError, ValueError):
            ttl = 0
        self._access[company_id] = (token, time.time() + ttl, fingerprint)
        return token
