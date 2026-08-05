"""Direct Google OAuth for Calendar - our client, not Pipedream's.

Two things forced this. A Meet link is only created when the event is written with
`conferenceData.createRequest` and `conferenceDataVersion=1` in the SAME request; a
prebuilt connector that does not expose those fields cannot mint one at all, and a
"video interview" with no link is a meeting nobody can attend. And a disconnect has to be
real - a token we hold is a token we must be able to hand back.

The token model is the one Google Ads already uses here: the refresh token lives on the
company's integrations row, access tokens are short-lived and kept in memory only, and a
refresh that fails is treated as a disconnection rather than a blip - because that is what
it is, and the alternative is every later call failing with an opaque 401 that nobody can
trace back to a revoked grant.
"""

from __future__ import annotations

import time
from urllib.parse import urlencode

import httpx

from app.core.config import (
    GOOGLE_CALENDAR_CLIENT_ID, GOOGLE_CALENDAR_CLIENT_SECRET, GOOGLE_CALENDAR_REDIRECT_URI,
)
from app.core.logger import get_logger
from app.repositories.integration_repository import IntegrationRepository

log = get_logger(__name__)

PROVIDER = "google_calendar"
_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN = "https://oauth2.googleapis.com/token"
_REVOKE = "https://oauth2.googleapis.com/revoke"

#: Read AND write. Read-only would be enough to show the diary and useless for the thing
#: the diary is for here - putting an interview in it, with a link, that the attendees
#: actually receive.
_SCOPE = "https://www.googleapis.com/auth/calendar"


class GoogleCalendarOAuthService:

    def __init__(self):
        self._integrations = IntegrationRepository()
        # company_id -> (access_token, expires_at_epoch)
        self._access: dict[str, tuple[str, float]] = {}

    def configured(self) -> bool:
        return bool(GOOGLE_CALENDAR_CLIENT_ID and GOOGLE_CALENDAR_CLIENT_SECRET
                    and GOOGLE_CALENDAR_REDIRECT_URI)

    def connected(self, company_id: str) -> bool:
        return bool(self.refresh_token_for(company_id))

    def status(self, company_id: str) -> dict:
        row = self._integrations.get_by_company_and_provider(company_id, PROVIDER) or {}
        config = row.get("config") or {}
        return {
            "provider": PROVIDER,
            "configured": self.configured(),
            "connected": bool(config.get("google_refresh_token")),
            # Holding a refresh token is not the same as Google still honouring it. A grant
            # can die without anybody here doing anything - revoked from the Google account
            # page, an org policy change, or (the one that will actually happen) the 7-day
            # expiry Google applies to apps still in Testing. Reported separately so the
            # screen can say "reconnect" instead of showing a green dot over a dead link.
            "needs_reconnect": bool(config.get("needs_reconnect")),
            "reconnect_reason": config.get("reconnect_reason"),
            "grant_failed_at": config.get("grant_failed_at"),
            "account": config.get("account_email"),
            "calendar_id": config.get("calendar_id") or "primary",
            "last_synced_at": config.get("last_synced_at"),
            "last_sync": config.get("last_sync"),
            # Off by default: a content slot is not a meeting, and filling somebody's
            # working diary with "Instagram post, 3pm" is how they turn the sync off.
            "push_content_slots": bool(config.get("push_content_slots")),
        }

    def _mark_grant_dead(self, company_id: str, reason: str) -> None:
        """Record that Google stopped honouring the grant - once, not on every retry.

        Written only when the flag is not already set: a sync that runs on a schedule
        would otherwise write this row every few minutes for as long as the connection
        stays broken, and the timestamp would drift away from when it actually broke -
        which is the one fact worth having when someone asks why the calendar went quiet.
        """
        row = self._integrations.get_by_company_and_provider(company_id, PROVIDER) or {}
        if (row.get("config") or {}).get("needs_reconnect"):
            return
        self._integrations.merge_config(company_id, PROVIDER, {
            "needs_reconnect": True,
            "reconnect_reason": reason[:300],
            "grant_failed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        })

    def _mark_grant_live(self, company_id: str) -> None:
        row = self._integrations.get_by_company_and_provider(company_id, PROVIDER) or {}
        if not (row.get("config") or {}).get("needs_reconnect"):
            return
        self._integrations.merge_config(company_id, PROVIDER, {
            "needs_reconnect": False, "reconnect_reason": None, "grant_failed_at": None,
        })

    # ── Consent ───────────────────────────────────────────────────────────────

    def authorize_url(self, company_id: str) -> str:
        return f"{_AUTH}?" + urlencode({
            "client_id": GOOGLE_CALENDAR_CLIENT_ID,
            "redirect_uri": GOOGLE_CALENDAR_REDIRECT_URI,
            "response_type": "code",
            "scope": f"{_SCOPE} https://www.googleapis.com/auth/userinfo.email",
            # offline + consent together are what actually return a refresh token. Without
            # prompt=consent Google omits it on a repeat authorisation, and the connection
            # dies silently at the first token expiry.
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": company_id,
        })

    async def exchange_code(self, company_id: str, code: str) -> dict:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(_TOKEN, data={
                "code": code,
                "client_id": GOOGLE_CALENDAR_CLIENT_ID,
                "client_secret": GOOGLE_CALENDAR_CLIENT_SECRET,
                "redirect_uri": GOOGLE_CALENDAR_REDIRECT_URI,
                "grant_type": "authorization_code",
            })
            body = r.json() if r.content else {}
            if r.status_code != 200 or not body.get("refresh_token"):
                err = body.get("error_description") or body.get("error") or r.text[:200]
                log.warning(f"google calendar oauth exchange failed ({r.status_code}): {err}")
                return {"success": False, "error": err}

            email = await self._account_email(c, body.get("access_token", ""))

        self._integrations.merge_config(company_id, PROVIDER, {
            "auth_mode": "direct_oauth",
            "google_refresh_token": body["refresh_token"],
            "account_email": email,
            "calendar_id": "primary",
        })
        row = self._integrations.get_by_company_and_provider(company_id, PROVIDER) or {}
        self._integrations.upsert({
            "company_id": company_id, "provider": PROVIDER, "status": "connected",
            "config": row.get("config") or {},
            "connection_id": row.get("connection_id"),
        })
        self._mark_grant_live(company_id)
        self._access[company_id] = (body.get("access_token", ""),
                                    time.time() + float(body.get("expires_in", 3600)) - 60)
        return {"success": True, "account": email}

    @staticmethod
    async def _account_email(client: httpx.AsyncClient, access_token: str) -> str | None:
        """Whose calendar this is. Shown on the connection so nobody has to guess which of
        their three Google accounts they granted."""
        if not access_token:
            return None
        try:
            r = await client.get("https://www.googleapis.com/oauth2/v2/userinfo",
                                 headers={"Authorization": f"Bearer {access_token}"})
            return (r.json() or {}).get("email") if r.status_code == 200 else None
        except Exception as e:
            log.info(f"google account lookup failed: {e}")
            return None

    # ── Tokens ────────────────────────────────────────────────────────────────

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
                "client_id": GOOGLE_CALENDAR_CLIENT_ID,
                "client_secret": GOOGLE_CALENDAR_CLIENT_SECRET,
                "grant_type": "refresh_token",
            })
        body = r.json() if r.content else {}
        if r.status_code != 200 or not body.get("access_token"):
            detail = body.get("error_description") or body.get("error") or f"HTTP {r.status_code}"
            log.warning(f"google calendar token refresh failed ({r.status_code}): {detail}")
            # A dead grant is a state, not a blip. Recording it is what lets the screen ask
            # for a reconnect instead of showing a connection that has quietly stopped
            # working - the difference between a user fixing it in ten seconds and a user
            # believing the sync is broken software.
            if r.status_code in (400, 401) or "grant" in str(detail).lower():
                self._mark_grant_dead(company_id, str(detail))
            return None

        token = body["access_token"]
        self._mark_grant_live(company_id)
        self._access[company_id] = (token, time.time() + float(body.get("expires_in", 3600)) - 60)
        return token

    # ── Disconnect ────────────────────────────────────────────────────────────

    async def revoke(self, company_id: str) -> dict:
        """Hand the grant back to Google, then forget it here.

        Told to Google as well as forgotten locally, because a user who disconnects has
        withdrawn permission - leaving a live refresh token on our side that simply is not
        used any more is not the same thing, and their Google account security page is
        where they will look to check.
        """
        refresh = self.refresh_token_for(company_id)
        revoked = False
        if refresh:
            try:
                async with httpx.AsyncClient(timeout=20) as c:
                    r = await c.post(_REVOKE, data={"token": refresh},
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
                revoked = r.status_code in (200, 400)   # 400 = already invalid
            except Exception as e:
                # Not fatal: the local grant still has to go, or "Disconnect" is a button
                # that leaves the connection standing.
                log.warning(f"google calendar revoke failed: {e}")
        self._access.pop(company_id, None)
        self._integrations.merge_config(company_id, PROVIDER, {
            "google_refresh_token": None, "account_email": None,
            "disconnected_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        })
        self._integrations.disconnect(company_id, PROVIDER)
        return {"revoked_at_google": revoked}
