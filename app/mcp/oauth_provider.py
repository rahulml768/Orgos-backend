"""The OAuth 2.1 authorization server behind Agentra's MCP connector.

Claude and ChatGPT add a remote MCP server as a "custom connector": they register
themselves (RFC 7591), send the person to /authorize, and swap the code for tokens at
/token. The SDK owns those endpoints and checks PKCE, redirect URIs and expiry. This class
owns what only Agentra can decide:

* who is consenting - the person signs in to Agentra and approves on our own consent page
  (frontend /connect/mcp), so a connector acts as exactly one person in exactly one
  workspace, never as "the company";
* what a token is worth - it carries that person and workspace, and nothing else. What
  they may see is worked out again on every tool call from their current role, so
  removing someone from the workspace takes effect at once, not when a token expires;
* how theft is contained - refresh tokens rotate, and one presented a second time revokes
  everything issued from that consent.
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from urllib.parse import urlparse
from uuid import uuid4

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from app.core.config import FRONTEND_URL, MCP_RESOURCE_URL
from app.core.logger import get_logger
from app.mcp.oauth_store import OAuthStore, parse_ts

log = get_logger(__name__)

#: One scope: "act as me in this workspace, within what my role allows". Finer scopes
#: would promise a separation the tools do not enforce - the role check is the boundary.
SCOPE = "agentra"

REQUEST_TTL = timedelta(minutes=10)    # time to sign in and click Allow
CODE_TTL = timedelta(minutes=5)        # the client swaps it within seconds
ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=30)

#: Redirect hosts of the clients we know. A consent page shows the client's own name,
#: which anyone registering a client chooses - so the page also says where the code will
#: go, and marks it verified only for these.
KNOWN_CLIENT_HOSTS = frozenset({"claude.ai", "claude.com", "chatgpt.com", "chat.openai.com"})
_LOOPBACK = frozenset({"localhost", "127.0.0.1", "[::1]", "::1"})


class AgentraAuthorizationCode(AuthorizationCode):
    company_id: str


class AgentraRefreshToken(RefreshToken):
    company_id: str
    family_id: str


class AgentraAccessToken(AccessToken):
    company_id: str
    family_id: str


def _same_resource(a: str | None, b: str) -> bool:
    return a is None or a.rstrip("/") == b.rstrip("/")


def redirect_hosts(client_info: dict) -> list[str]:
    return sorted({(urlparse(str(u)).hostname or "") for u in (client_info.get("redirect_uris") or [])})


def is_verified_client(client_info: dict) -> bool:
    hosts = redirect_hosts(client_info)
    return bool(hosts) and all(h in KNOWN_CLIENT_HOSTS for h in hosts)


class AgentraOAuthProvider:
    """Implements mcp.server.auth.provider.OAuthAuthorizationServerProvider."""

    def __init__(self, store: OAuthStore | None = None):
        self._store = store or OAuthStore()

    @staticmethod
    async def _run(fn, *args, **kwargs):
        return await asyncio.to_thread(fn, *args, **kwargs)

    # ── Registration ───────────────────────────────────────────────────────────

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        info = await self._run(self._store.get_client, client_id)
        return OAuthClientInformationFull.model_validate(info) if info else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        # A code is a credential, so it may only travel over TLS - or stay on the person's
        # own machine, which is where desktop clients and the MCP Inspector listen.
        for uri in client_info.redirect_uris or []:
            parsed = urlparse(str(uri))
            if parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in _LOOPBACK):
                continue
            raise RegistrationError("invalid_redirect_uri",
                                    f"Redirect URIs must be https or loopback, got {uri}")
        if not client_info.client_id:
            raise RegistrationError("invalid_client_metadata", "client_id missing")
        await self._run(self._store.save_client, client_info.client_id,
                        client_info.model_dump(mode="json", exclude_none=True))
        log.info(f"mcp oauth: registered client {client_info.client_id} "
                 f"({client_info.client_name or 'unnamed'}) -> {redirect_hosts(client_info.model_dump(mode='json'))}")

    # ── Authorization ──────────────────────────────────────────────────────────

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if not _same_resource(params.resource, MCP_RESOURCE_URL):
            raise AuthorizeError("invalid_request", f"Unknown resource {params.resource}")
        scopes = params.scopes or [SCOPE]
        if any(s != SCOPE for s in scopes):
            raise AuthorizeError("invalid_scope", f"The only scope is '{SCOPE}'")
        request_id = await self._run(self._store.create_request, client.client_id, {
            "state": params.state,
            "scopes": scopes,
            "code_challenge": params.code_challenge,
            "redirect_uri": str(params.redirect_uri),
            "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
            "resource": params.resource,
        }, REQUEST_TTL)
        # The person signs in (if they are not already) and decides on our page; the
        # frontend's proxy sends a signed-out visitor to /login and back here afterwards.
        return f"{FRONTEND_URL}/connect/mcp?request={request_id}"

    async def load_authorization_code(self, client: OAuthClientInformationFull,
                                      authorization_code: str) -> AgentraAuthorizationCode | None:
        row = await self._run(self._store.get_code, authorization_code)
        if not row or row["client_id"] != client.client_id:
            return None
        return AgentraAuthorizationCode(
            code=authorization_code,
            scopes=list(row["scopes"]),
            expires_at=parse_ts(row["expires_at"]).timestamp(),
            client_id=row["client_id"],
            code_challenge=row["code_challenge"],
            redirect_uri=row["redirect_uri"],
            redirect_uri_provided_explicitly=row["redirect_uri_provided_explicitly"],
            resource=row.get("resource"),
            subject=str(row["user_id"]),
            company_id=str(row["company_id"]),
        )

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AgentraAuthorizationCode) -> OAuthToken:
        # The SDK has checked PKCE, the redirect URI and expiry against the row it loaded.
        # Taking the row now is what makes the code single-use: two exchanges racing with
        # the same code - a replay - cannot both get it.
        row = await self._run(self._store.take_code, authorization_code.code)
        if not row:
            raise TokenError("invalid_grant", "authorization code already used")
        return await self._issue(client.client_id, str(row["user_id"]), str(row["company_id"]),
                                 list(row["scopes"]), row.get("resource"), family_id=str(uuid4()))

    # ── Refresh ────────────────────────────────────────────────────────────────

    async def load_refresh_token(self, client: OAuthClientInformationFull,
                                 refresh_token: str) -> AgentraRefreshToken | None:
        row = await self._run(self._store.get_token, refresh_token, "refresh")
        if not row or row["client_id"] != client.client_id:
            return None
        if row.get("revoked_at"):
            # Rotation means a legitimate client never presents a refresh token twice.
            # A second use is a copy, so nothing issued from this consent stays valid.
            log.warning(f"mcp oauth: reused refresh token, revoking family {row['family_id']}")
            await self._run(self._store.revoke_family, str(row["family_id"]))
            return None
        expires = parse_ts(row.get("expires_at"))
        return AgentraRefreshToken(
            token=refresh_token, client_id=row["client_id"], scopes=list(row["scopes"]),
            expires_at=int(expires.timestamp()) if expires else None,
            subject=str(row["user_id"]), company_id=str(row["company_id"]),
            family_id=str(row["family_id"]),
        )

    async def exchange_refresh_token(self, client: OAuthClientInformationFull,
                                     refresh_token: AgentraRefreshToken, scopes: list[str]) -> OAuthToken:
        consumed = await self._run(self._store.revoke_if_live, refresh_token.token, "refresh")
        if not consumed:
            # Lost a race with another refresh of the same token: treat it as reuse.
            await self._run(self._store.revoke_family, refresh_token.family_id)
            raise TokenError("invalid_grant", "refresh token already used")
        return await self._issue(client.client_id, refresh_token.subject, refresh_token.company_id,
                                 scopes or refresh_token.scopes, None,
                                 family_id=refresh_token.family_id)

    # ── Access ─────────────────────────────────────────────────────────────────

    async def load_access_token(self, token: str) -> AgentraAccessToken | None:
        row = await self._run(self._store.get_token, token, "access")
        if not row or row.get("revoked_at"):
            return None
        expires = parse_ts(row.get("expires_at"))
        if expires and expires.timestamp() < time.time():
            return None
        if not _same_resource(row.get("resource"), MCP_RESOURCE_URL):
            return None
        return AgentraAccessToken(
            token=token, client_id=row["client_id"], scopes=list(row["scopes"]),
            expires_at=int(expires.timestamp()) if expires else None,
            resource=row.get("resource"), subject=str(row["user_id"]),
            company_id=str(row["company_id"]), family_id=str(row["family_id"]),
        )

    async def revoke_token(self, token: AgentraAccessToken | AgentraRefreshToken) -> None:
        # Either half revokes the pair: a client disconnecting means all of it.
        await self._run(self._store.revoke_family, token.family_id)

    # ── Issue ──────────────────────────────────────────────────────────────────

    async def _issue(self, client_id: str, user_id: str, company_id: str, scopes: list[str],
                     resource: str | None, *, family_id: str) -> OAuthToken:
        common = dict(family_id=family_id, client_id=client_id, user_id=user_id,
                      company_id=company_id, scopes=scopes, resource=resource or MCP_RESOURCE_URL)
        access, _ = await self._run(self._store.create_token, kind="access", ttl=ACCESS_TTL, **common)
        refresh, _ = await self._run(self._store.create_token, kind="refresh", ttl=REFRESH_TTL, **common)
        return OAuthToken(access_token=access, token_type="Bearer",
                          expires_in=int(ACCESS_TTL.total_seconds()),
                          refresh_token=refresh, scope=" ".join(scopes))


# ── Consent (called by the API the consent page talks to) ──────────────────────

class ConsentError(Exception):
    """The request cannot be decided: gone, expired, or this person may not consent."""


def consent_details(request_id: str, *, store: OAuthStore | None = None) -> dict:
    """What the consent page shows. Raises ConsentError when the link is no longer live."""
    store = store or OAuthStore()
    req = store.get_request(request_id)
    if not req:
        raise ConsentError("This connection request has expired. Start again from Claude or ChatGPT.")
    info = store.get_client(req["client_id"]) or {}
    return {
        "client_name": info.get("client_name") or "An application",
        "client_uri": info.get("client_uri"),
        "redirect_hosts": redirect_hosts(info),
        "verified": is_verified_client(info),
        "scopes": req["params"].get("scopes") or [SCOPE],
        "expires_at": req["expires_at"],
    }


def complete_consent(request_id: str, *, user_id: str, company_id: str, allow: bool,
                     store: OAuthStore | None = None) -> str:
    """Decide a request and return where to send the browser next - back to the client,
    with a code or with access_denied. The request is consumed either way, so the same link
    cannot be approved later by someone else who gets hold of it."""
    store = store or OAuthStore()
    req = store.take_request(request_id)
    if not req:
        raise ConsentError("This connection request has expired or was already answered.")
    p = req["params"]
    if not allow:
        return construct_redirect_uri(p["redirect_uri"], error="access_denied",
                                      error_description="The person declined", state=p.get("state"))
    code = store.create_code(
        client_id=req["client_id"], user_id=user_id, company_id=company_id,
        scopes=p.get("scopes") or [SCOPE], code_challenge=p["code_challenge"],
        redirect_uri=p["redirect_uri"],
        redirect_uri_provided_explicitly=bool(p.get("redirect_uri_provided_explicitly")),
        resource=p.get("resource"), ttl=CODE_TTL,
    )
    log.info(f"mcp oauth: consent granted user={user_id} company={company_id} client={req['client_id']}")
    return construct_redirect_uri(p["redirect_uri"], code=code, state=p.get("state"))
