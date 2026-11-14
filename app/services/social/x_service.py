"""
X (Twitter), connected with our own OAuth client and called directly.

Not through an integrations backend: the founder wanted posts on X alongside LinkedIn, and
the backend route needed a developer app anyway (neither connector platform manages X
auth), so the app is ours and so are the calls - one less hop between an approved post
and the platform, and no vendor between us and X's error messages.

OAuth 2.0 with PKCE, confidential client. X ROTATES REFRESH TOKENS: every refresh returns
a new one and the old one stops working, so the new token is written back before the
access token is used. Losing that write would disconnect the workspace at the next
refresh - which is why refreshes are serialised per company.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

from app.core.config import X_CLIENT_ID, X_CLIENT_SECRET, X_REDIRECT_URI
from app.core.logger import get_logger
from app.repositories.integration_repository import IntegrationRepository

log = get_logger(__name__)

PROVIDER = "twitter"
_AUTH = "https://x.com/i/oauth2/authorize"
_API = "https://api.x.com/2"
_TOKEN = f"{_API}/oauth2/token"
# offline.access is what returns a refresh token; without it the connection dies in 2h.
_SCOPES = "tweet.read tweet.write users.read media.write offline.access"
STATE_TTL = 600
STATE_COOKIE = "x_oauth"
COOKIE_PATH = urlsplit(X_REDIRECT_URI).path.rsplit("/", 1)[0]
COOKIE_SECURE = urlsplit(X_REDIRECT_URI).scheme == "https"
COOKIE_SAMESITE = "none" if COOKIE_SECURE else "lax"

# company_id -> (access_token, expires_at_epoch). Access tokens live two hours.
_ACCESS: dict[str, tuple[str, float]] = {}
_REFRESH_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(company_id: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _REFRESH_LOCKS.setdefault(company_id, threading.Lock())


def _basic_auth() -> str:
    return "Basic " + base64.b64encode(f"{X_CLIENT_ID}:{X_CLIENT_SECRET}".encode()).decode()


def _api_error(r: httpx.Response) -> str:
    """X's own words for what went wrong - its `detail` names the fix (a missing scope, a
    duplicate post, a tier limit) far better than a status code does."""
    # 402 is X saying the developer account has no API credits left: it is billed by use, and with
    # a zero balance every post is refused however correct it is. The fix is on X's side, so say so.
    if r.status_code == 402:
        return ("X refused the post because its developer account has no API credits. Add credits at "
                "console.x.com (Billing, then Credits) and publish again.")
    if r.status_code == 429:
        return "X says too many posts were sent just now. Wait a little and publish again."
    try:
        body = r.json()
    except ValueError:
        return f"X returned {r.status_code}"
    detail = (body.get("detail") or body.get("title")
              or "; ".join(str(e.get("message") or e) for e in (body.get("errors") or [])))
    return f"X returned {r.status_code}: {detail or body}"[:300]


class XService:

    def __init__(self):
        self._integrations = IntegrationRepository()

    @staticmethod
    def configured() -> bool:
        return bool(X_CLIENT_ID and X_CLIENT_SECRET and X_REDIRECT_URI)

    # ── consent ───────────────────────────────────────────────────────────────

    @staticmethod
    def _challenge(verifier: str) -> str:
        return base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    def begin_authorization(self, company_id: str) -> tuple[str, str]:
        """The consent URL, and the PKCE verifier the callback must present."""
        verifier = secrets.token_urlsafe(48)
        challenge = self._challenge(verifier)
        now = int(time.time())
        state = jwt.encode({"sub": company_id, "aud": "x_callback", "iat": now,
                            "exp": now + STATE_TTL, "nonce": challenge},
                           X_CLIENT_SECRET, algorithm="HS256")
        url = f"{_AUTH}?" + urlencode({
            "response_type": "code",
            "client_id": X_CLIENT_ID,
            "redirect_uri": X_REDIRECT_URI,
            "scope": _SCOPES,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        return url, verifier

    def validate_state(self, state: str, verifier: str) -> str:
        """The workspace this consent belongs to - only for the browser that started it."""
        try:
            claims = jwt.decode(state, X_CLIENT_SECRET, algorithms=["HS256"],
                                audience="x_callback",
                                options={"require": ["sub", "aud", "iat", "exp"]})
        except (jwt.InvalidTokenError, TypeError) as exc:
            raise ValueError("Invalid or expired connection request. "
                             "Start again from Integrations.") from exc
        nonce = claims.get("nonce")
        if (not verifier or not isinstance(nonce, str)
                or not hmac.compare_digest(nonce, self._challenge(verifier))):
            raise ValueError("Connection request belongs to another browser. "
                             "Start again from Integrations.")
        return claims["sub"]

    async def exchange_code(self, company_id: str, code: str, *, code_verifier: str) -> dict:
        try:
            async with httpx.AsyncClient(timeout=30) as c:
                r = await c.post(_TOKEN, headers={"Authorization": _basic_auth()}, data={
                    "code": code, "grant_type": "authorization_code",
                    "redirect_uri": X_REDIRECT_URI, "code_verifier": code_verifier,
                })
                body = r.json() if r.content else {}
                if r.status_code != 200 or not body.get("refresh_token"):
                    log.warning(f"X token exchange failed: {_api_error(r)}")
                    return {"success": False,
                            "error": "X did not complete authorisation. Please connect again."}
                granted = set(str(body.get("scope") or "").split())
                if "tweet.write" not in granted:
                    return {"success": False,
                            "error": "Posting permission was not granted. Connect again and "
                                     "allow Agentra to post."}
                me = await c.get(f"{_API}/users/me",
                                 headers={"Authorization": f"Bearer {body['access_token']}"})
                user = ((me.json() or {}).get("data") or {}) if me.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            return {"success": False, "error": "Could not reach X. Please connect again."}

        row = self._integrations.get_by_company_and_provider(company_id, PROVIDER) or {}
        config = {**(row.get("config") or {}),
                  "auth_mode": "direct_oauth",
                  "x_refresh_token": body["refresh_token"],
                  "x_user_id": user.get("id") or "",
                  "x_username": user.get("username") or "",
                  "x_scopes": sorted(granted),
                  "needs_reconnect": False, "reconnect_reason": None}
        saved = self._integrations.upsert({
            "company_id": company_id, "provider": PROVIDER, "status": "connected",
            "account_ref": user.get("username") or row.get("account_ref") or "",
            "config": config, "connection_id": None,
        })
        if not saved:
            return {"success": False, "error": "Could not save the connection. Please try again."}
        _ACCESS[company_id] = (body["access_token"],
                               time.time() + max(0, float(body.get("expires_in") or 7200) - 60))
        return {"success": True, "username": user.get("username") or ""}

    # ── tokens ────────────────────────────────────────────────────────────────

    def _row(self, company_id: str) -> dict:
        row = self._integrations.get_by_company_and_provider(company_id, PROVIDER) or {}
        return row if row.get("status") == "connected" else {}

    def access_token(self, company_id: str) -> str | None:
        cached = _ACCESS.get(company_id)
        if cached and cached[1] > time.time() and self._row(company_id):
            return cached[0]
        with _lock_for(company_id):
            # Another thread may have refreshed while this one waited - and since the
            # refresh token rotates, refreshing again with the old one would fail.
            cached = _ACCESS.get(company_id)
            if cached and cached[1] > time.time():
                return cached[0]
            row = self._row(company_id)
            refresh = (row.get("config") or {}).get("x_refresh_token")
            if not refresh:
                return None
            try:
                r = httpx.post(_TOKEN, timeout=30, headers={"Authorization": _basic_auth()},
                               data={"grant_type": "refresh_token", "refresh_token": refresh})
                body = r.json() if r.content else {}
            except (httpx.HTTPError, ValueError):
                return None
            if r.status_code != 200 or not body.get("access_token"):
                _ACCESS.pop(company_id, None)
                # Only a rejected grant means the founder must reconnect; a network or
                # server error is temporary and must not disconnect a working account.
                if body.get("error") == "invalid_request" or r.status_code in (400, 401):
                    self._integrations.update(row["id"], {
                        "status": "disconnected",
                        "config": {**(row.get("config") or {}), "needs_reconnect": True,
                                   "reconnect_reason": "X access expired or was revoked. "
                                                       "Reconnect X."}})
                log.warning(f"X token refresh failed for {company_id}: {_api_error(r)}")
                return None
            # Written back BEFORE use: the old refresh token is dead from this moment.
            new_refresh = body.get("refresh_token") or refresh
            self._integrations.update(row["id"], {
                "config": {**(row.get("config") or {}), "x_refresh_token": new_refresh}})
            token = body["access_token"]
            _ACCESS[company_id] = (token, time.time()
                                   + max(0, float(body.get("expires_in") or 7200) - 60))
            return token

    # ── publishing ────────────────────────────────────────────────────────────

    def _image_bytes(self, company_id: str, asset_id: str) -> tuple[bytes | None, str]:
        from app.services.content.asset_generation_service import AssetGenerationService
        asset = AssetGenerationService().get_asset(asset_id) or {}
        # The workspace comes from the caller, never from the asset.
        if asset.get("company_id") != company_id:
            return None, "that image belongs to another workspace or does not exist"
        path = Path(str(asset.get("file_path") or ""))
        if not path.is_file():
            return None, "the image file is missing on disk"
        return path.read_bytes(), ""

    def _upload_media(self, token: str, data: bytes) -> tuple[str | None, str]:
        r = httpx.post(f"{_API}/media/upload", timeout=60,
                       headers={"Authorization": f"Bearer {token}"},
                       data={"media_category": "tweet_image"},
                       files={"media": ("image.png", data, "image/png")})
        if r.status_code not in (200, 201):
            return None, _api_error(r)
        body = r.json() or {}
        media_id = str((body.get("data") or {}).get("id") or body.get("media_id_string") or "")
        return (media_id or None), ("" if media_id else "X accepted the image but gave no id")

    def publish(self, company_id: str, text: str, *, asset_id: str = "") -> dict:
        """Post to the connected X account. With an image when one is given - never quietly
        without it, because a post that goes out missing its picture is not the post that
        was approved."""
        token = self.access_token(company_id)
        if not token:
            return {"success": False, "needs_reconnect": True,
                    "error": "X isn't connected, or its access has expired. Connect X in "
                             "Integrations, then approve again."}
        payload: dict = {"text": text}
        try:
            if asset_id:
                data, why = self._image_bytes(company_id, asset_id)
                if not data:
                    return {"success": False, "error": f"Image not posted to X: {why}"}
                media_id, why = self._upload_media(token, data)
                if not media_id:
                    return {"success": False, "error": f"Image not posted to X: {why}"}
                payload["media"] = {"media_ids": [media_id]}
            r = httpx.post(f"{_API}/tweets", json=payload, timeout=30,
                           headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as e:
            return {"success": False, "error": f"Could not reach X: {str(e)[:120]}"}
        if r.status_code not in (200, 201):
            return {"success": False, "error": _api_error(r)}
        tweet_id = str(((r.json() or {}).get("data") or {}).get("id") or "")
        if not tweet_id:
            return {"success": False, "error": "X accepted the request but returned no post id"}
        row = self._row(company_id)
        handle = (row.get("config") or {}).get("x_username") or "i/web"
        link = (f"https://x.com/{handle}/status/{tweet_id}" if handle != "i/web"
                else f"https://x.com/i/web/status/{tweet_id}")
        log.info(f"[x] published {tweet_id} for {company_id}")
        return {"success": True, "link": link, "summary": "Posted on X.", "id": tweet_id}
