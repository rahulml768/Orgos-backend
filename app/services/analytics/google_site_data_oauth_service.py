"""
Direct Google OAuth for Google Analytics and Search Console - one consent, both products.

Both are read-only reporting APIs that we already call ourselves (analytics_reports_service);
the only thing a connector platform added was holding the token. Holding it here instead
means the consent screen says Agentra, the customer's traffic data passes through nobody
else, and one Google sign-in connects both.

The same shape as google_ads_oauth_service: a signed state bound to the browser that started
it (PKCE verifier in an httponly cookie), refresh tokens stored per company on the
integrations row, access tokens short-lived and kept in memory only. A workspace is saved as
connected only for the products whose scope Google actually granted - with granular consent
a person can untick one.

Off until GOOGLE_SITE_DATA_REDIRECT_URI is set: the redirect has to be registered on the
OAuth client in Google Cloud first, and until it is, connecting keeps going the old way.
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
    GOOGLE_SITE_DATA_CLIENT_ID, GOOGLE_SITE_DATA_CLIENT_SECRET, GOOGLE_SITE_DATA_REDIRECT_URI,
)
from app.core.logger import get_logger
from app.repositories.integration_repository import IntegrationRepository

log = get_logger(__name__)

#: provider -> the scope that reads it.
SCOPES = {
    "google_analytics": "https://www.googleapis.com/auth/analytics.readonly",
    "google_search_console": "https://www.googleapis.com/auth/webmasters.readonly",
}
#: The path segment under /integrations for authorize and callback.
PATH = "google-site-data"
AUTH_MODE = "direct_oauth"

_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN = "https://oauth2.googleapis.com/token"
_AUDIENCE = "google_site_data_callback"
STATE_TTL = 600
STATE_COOKIE = "google_site_data_oauth"
COOKIE_PATH = urlsplit(GOOGLE_SITE_DATA_REDIRECT_URI).path.rsplit("/", 1)[0] or "/"
COOKIE_SECURE = urlsplit(GOOGLE_SITE_DATA_REDIRECT_URI).scheme == "https"
COOKIE_SAMESITE = "none" if COOKIE_SECURE else "lax"

# company_id -> (access_token, expires_at_epoch, refresh_token_fingerprint). Module level:
# the service is constructed per call, and a token is good for an hour.
_access: dict[str, tuple[str, float, str]] = {}


def configured() -> bool:
    return bool(GOOGLE_SITE_DATA_CLIENT_ID and GOOGLE_SITE_DATA_CLIENT_SECRET
                and GOOGLE_SITE_DATA_REDIRECT_URI)


def is_direct(row: dict | None) -> bool:
    """This connection is one of ours, not a connector platform's."""
    return bool(row) and (row.get("config") or {}).get("auth_mode") == AUTH_MODE \
        and bool((row.get("config") or {}).get("google_refresh_token"))


class GoogleSiteDataOAuthService:

    def __init__(self):
        self._integrations = IntegrationRepository()

    # ── consent ───────────────────────────────────────────────────────────────

    @staticmethod
    def _challenge(verifier: str) -> str:
        return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    def begin_authorization(self, company_id: str) -> tuple[str, str]:
        """(Google consent URL, verifier for the httponly cookie). Only the authenticated
        authorize endpoint calls this, so the browser binding cannot be minted by a link."""
        verifier = secrets.token_urlsafe(48)
        challenge = self._challenge(verifier)
        now = int(time.time())
        state = jwt.encode({"sub": company_id, "aud": _AUDIENCE, "iat": now,
                            "exp": now + STATE_TTL, "nonce": challenge},
                           GOOGLE_SITE_DATA_CLIENT_SECRET, algorithm="HS256")
        url = f"{_AUTH}?" + urlencode({
            "client_id": GOOGLE_SITE_DATA_CLIENT_ID,
            "redirect_uri": GOOGLE_SITE_DATA_REDIRECT_URI,
            "response_type": "code",
            "scope": " ".join(SCOPES.values()),
            # offline + consent together are what return a refresh token every time.
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        return url, verifier

    def validate_state(self, state: str, verifier: str) -> str:
        """The workspace this consent was started for, or ValueError."""
        try:
            if not GOOGLE_SITE_DATA_CLIENT_SECRET:
                raise ValueError("OAuth is not configured")
            claims = jwt.decode(state, GOOGLE_SITE_DATA_CLIENT_SECRET, algorithms=["HS256"],
                                audience=_AUDIENCE,
                                options={"require": ["sub", "aud", "iat", "exp"]})
            if not isinstance(claims["sub"], str) or not claims["sub"]:
                raise ValueError("Missing workspace")
        except (jwt.InvalidTokenError, ValueError, TypeError) as exc:
            raise ValueError("Invalid or expired connection request. Start again from Connectors.") from exc
        nonce = claims.get("nonce")
        if (not verifier or not isinstance(nonce, str)
                or not hmac.compare_digest(nonce, self._challenge(verifier))):
            raise ValueError("Connection request belongs to another browser. Start again from Connectors.")
        return claims["sub"]

    async def exchange_code(self, company_id: str, code: str, *, code_verifier: str) -> dict:
        """{"success": True, "connected": [providers]} or {"success": False, "error"}."""
        try:
            async with httpx.AsyncClient(timeout=30) as c:
                r = await c.post(_TOKEN, data={
                    "code": code,
                    "client_id": GOOGLE_SITE_DATA_CLIENT_ID,
                    "client_secret": GOOGLE_SITE_DATA_CLIENT_SECRET,
                    "redirect_uri": GOOGLE_SITE_DATA_REDIRECT_URI,
                    "grant_type": "authorization_code",
                    "code_verifier": code_verifier,
                })
            body = r.json() if r.content else {}
        except (httpx.HTTPError, ValueError):
            return {"success": False, "error": "Could not reach Google. Please start the connection again."}
        if (r.status_code != 200 or not isinstance(body, dict)
                or not body.get("refresh_token") or not body.get("access_token")):
            return {"success": False, "error": "Google did not complete authorization. Please connect again."}

        granted = set(str(body.get("scope") or "").split())
        providers = [p for p, scope in SCOPES.items() if scope in granted]
        if not providers:
            return {"success": False, "error": "Neither Analytics nor Search Console access was granted. "
                                               "Please connect again and allow at least one."}
        for provider in providers:
            row = self._integrations.get_by_company_and_provider(company_id, provider) or {}
            saved = self._integrations.upsert({
                "company_id": company_id, "provider": provider, "status": "connected",
                "account_ref": row.get("account_ref") or "",
                "config": {**(row.get("config") or {}), "auth_mode": AUTH_MODE,
                           "google_refresh_token": body["refresh_token"],
                           "needs_reconnect": False, "reconnect_reason": None},
                "connection_id": None,
            })
            if not saved:
                return {"success": False, "error": "Could not save the connection. Please try again."}
        _access.pop(company_id, None)
        return {"success": True, "connected": providers}

    # ── tokens ────────────────────────────────────────────────────────────────

    async def access_token(self, company_id: str, provider: str) -> str | None:
        """A live access token for one of our own connections, or None. The stored consent
        is checked first, so a workspace disconnected elsewhere stops at once."""
        row = self._integrations.get_by_company_and_provider(company_id, provider) or {}
        if row.get("status") != "connected" or not is_direct(row):
            return None
        refresh = row["config"]["google_refresh_token"]
        fingerprint = hashlib.sha256(refresh.encode()).hexdigest()
        cached = _access.get(company_id)
        if cached and cached[1] > time.time() and cached[2] == fingerprint:
            return cached[0]
        try:
            async with httpx.AsyncClient(timeout=30) as c:
                r = await c.post(_TOKEN, data={
                    "refresh_token": refresh,
                    "client_id": GOOGLE_SITE_DATA_CLIENT_ID,
                    "client_secret": GOOGLE_SITE_DATA_CLIENT_SECRET,
                    "grant_type": "refresh_token",
                })
            body = r.json() if r.content else {}
        except (httpx.HTTPError, ValueError):
            return None
        if r.status_code != 200 or not isinstance(body, dict) or not body.get("access_token"):
            _access.pop(company_id, None)
            # Only a rejected grant ends the connection; a network failure is temporary.
            if isinstance(body, dict) and body.get("error") == "invalid_grant" and row.get("id"):
                self._integrations.update(row["id"], {
                    "status": "disconnected",
                    "config": {**row["config"], "needs_reconnect": True,
                               "reconnect_reason": "Google authorization expired or was revoked. Connect again."},
                })
            return None
        try:
            ttl = max(0, float(body.get("expires_in", 3600)) - 60)
        except (TypeError, ValueError):
            ttl = 0
        _access[company_id] = (body["access_token"], time.time() + ttl, fingerprint)
        return body["access_token"]
