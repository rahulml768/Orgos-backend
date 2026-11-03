"""Sign in with Google: the same account, reached without a password.

The flow is the standard authorization-code one. The browser is sent to Google, Google sends it
back to /auth/google/callback with a code, and the code is exchanged here (never in the browser)
for the person's verified email and name. From there it is the same account and the same session
token as a password login - the rest of the app cannot tell the two apart.

Two things are checked because the flow crosses sites:
  * `state` is signed and expires, and carries a nonce that must match a cookie set on this
    browser at the start. A callback someone else triggered (a link they sent, a page that
    redirects here) has no matching cookie and is refused - otherwise a stranger could sign a
    victim into the stranger's account.
  * Only an email Google itself marks as verified is accepted.

A new person gets a random password nobody knows, so the account can only be entered through
Google until they set one.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from urllib.parse import urlencode

import httpx

from app.core.config import FRONTEND_URL, JWT_SECRET, PUBLIC_BACKEND_URL
from app.core.exceptions import AppException
from app.core.logger import get_logger

log = get_logger(__name__)

CLIENT_ID = os.getenv("GOOGLE_SIGNIN_CLIENT_ID") or os.getenv("GOOGLE_CLIENT_ID") or ""
CLIENT_SECRET = os.getenv("GOOGLE_SIGNIN_CLIENT_SECRET") or os.getenv("GOOGLE_CLIENT_SECRET") or ""
REDIRECT_URI = f"{PUBLIC_BACKEND_URL.rstrip('/')}/api/v1/auth/google/callback"
COOKIE = "g_state"
COOKIE_PATH = "/api/v1/auth/google"
STATE_TTL_SECONDS = 600

_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_URL = "https://oauth2.googleapis.com/token"
_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"


def enabled() -> bool:
    return bool(CLIENT_ID and CLIENT_SECRET)


def safe_next(path: str | None) -> str:
    """Only a path on this site: `next` arrives in a URL, so anyone can put anything in it."""
    path = (path or "").strip()
    return path if path.startswith("/") and not path.startswith("//") else ""


def _sign(payload: str) -> str:
    return hmac.new(JWT_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_state(nonce: str, next_path: str) -> str:
    body = base64.urlsafe_b64encode(json.dumps(
        {"n": nonce, "x": int(time.time()) + STATE_TTL_SECONDS, "next": safe_next(next_path)}
    ).encode()).decode().rstrip("=")
    return f"{body}.{_sign(body)}"


def read_state(state: str, cookie_nonce: str | None) -> dict:
    """The state's contents, or AppException if it is forged, expired, or not from this browser."""
    try:
        body, sig = state.rsplit(".", 1)
        if not hmac.compare_digest(sig, _sign(body)):
            raise ValueError("signature")
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if int(data["x"]) < time.time():
            raise ValueError("expired")
        if not cookie_nonce or not hmac.compare_digest(str(data["n"]), cookie_nonce):
            raise ValueError("browser")
        return data
    except Exception as e:
        raise AppException(400, "BAD_STATE", f"Sign-in could not be verified ({e}). Try again.")


def start(next_path: str = "") -> tuple[str, str]:
    """(the URL to send the browser to, the nonce to set as a cookie)."""
    if not enabled():
        raise AppException(503, "GOOGLE_OFF", "Google sign-in is not set up on this server.")
    nonce = secrets.token_urlsafe(24)
    query = urlencode({
        "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI, "response_type": "code",
        "scope": "openid email profile", "state": make_state(nonce, next_path),
        "access_type": "online", "prompt": "select_account",
    })
    return f"{_AUTH_URL}?{query}", nonce


def _profile_from_code(code: str) -> dict:
    with httpx.Client(timeout=20) as client:
        token = client.post(_TOKEN_URL, data={
            "code": code, "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET,
            "redirect_uri": REDIRECT_URI, "grant_type": "authorization_code"})
        if token.status_code != 200:
            log.warning(f"Google token exchange refused: {token.status_code} {token.text[:160]}")
            raise AppException(400, "GOOGLE_REFUSED", "Google did not accept the sign-in. Try again.")
        access = token.json().get("access_token")
        info = client.get(_USERINFO_URL, headers={"Authorization": f"Bearer {access}"})
        if info.status_code != 200:
            raise AppException(400, "GOOGLE_REFUSED", "Could not read your Google profile.")
        return info.json()


def finish(code: str, state: str, cookie_nonce: str | None) -> tuple[dict, str]:
    """(the same session dict a password login returns, the path to land on)."""
    data = read_state(state, cookie_nonce)
    profile = _profile_from_code(code)
    email = str(profile.get("email") or "").strip().lower()
    if not email or profile.get("email_verified") is not True:
        raise AppException(400, "EMAIL_NOT_VERIFIED", "Google has not verified this email address.")
    from app.core.container import container
    return container.auth.sign_in_with_google(
        email=email,
        first_name=str(profile.get("given_name") or ""),
        last_name=str(profile.get("family_name") or ""),
    ), data.get("next") or ""
