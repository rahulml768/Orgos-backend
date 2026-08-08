"""
Composio, as a first-class integrations backend.

Set up the way Pipedream is: server-side, one project key held by us, and a connected
account per company per app. A founder never sees a key - they press Connect, Composio's
hosted page takes them through the vendor's OAuth, and what comes back is an id we store on
the same `integrations` row Pipedream already uses.

Two differences from Pipedream shape the code below:

  IT IS AN API KEY, NOT AN OAUTH CLIENT. Pipedream needs a client-credentials round trip
  before every call; Composio takes a static `x-api-key`. One less failure mode, and no
  token cache to go stale.

  THE CONNECT FLOW IS A REDIRECT, NOT AN SDK. Pipedream returns a short-lived token its
  frontend SDK consumes. Composio returns a hosted URL to send the user to. Both are
  allowed by `begin_connect`'s contract, which is why that contract returns a dict with a
  labelled shape rather than a bare string.

AUTH CONFIGS: Composio wants an `auth_config_id` per toolkit - it is where the OAuth app's
own credentials live. Those are created once in Composio's dashboard, so they arrive here
as config (`COMPOSIO_AUTH_CONFIGS`) rather than being invented at runtime. A toolkit with
no auth config is not connectable, and says so, instead of failing inside the redirect.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.core.config import (
    COMPOSIO_API_KEY,
    COMPOSIO_AUTH_CONFIGS,
    COMPOSIO_BASE_URL,
    COMPOSIO_CALLBACK_URL,
    callback_url_for_origin,
)
from app.core.logger import get_logger
from app.integrations import actions as capabilities
from app.integrations.base import ToolProvider, failure

log = get_logger(__name__)

_API = "/api/v3.1"
#: Composio has not moved everything to v3.1. Creating a connection link is still v3, and
#: the v3.1 endpoint for it actively refuses Composio-managed OAuth configs - so the
#: version is per-endpoint, not per-client.
_API_V3 = "/api/v3"

#: Composio stores the connected account under a user id we choose. The company is the
#: right unit - the same thing Pipedream is given as `external_user_id` - so a workspace's
#: connection survives the person who set it up leaving.
def _user_id(company_id: str) -> str:
    return f"company_{company_id}"


#: How long a discovered auth-config map is trusted. Short, because the cost of being
#: stale is a founder creating a config in the dashboard and being told it doesn't exist.
_CONFIG_CACHE_SECONDS = 300


def _error_text(body: Any) -> str:
    """Whatever Composio put the message in, as a string.

    `error` is an object on some routes ({"message": ...}) and a bare string on others,
    and `message` sits at the top level on a third. Reading one shape and assuming the
    rest threw an AttributeError inside the branch whose whole job is explaining a
    failure - which converts a helpful message into a 500.
    """
    if not isinstance(body, dict):
        return str(body or "")
    error = body.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or error.get("detail") or error)
    return str(error or body.get("message") or "")


class ComposioProvider(ToolProvider):

    name = "composio"

    def __init__(self) -> None:
        self._configs: dict[str, str] = {}
        self._configs_fetched_at: float = 0.0

    # ── Plumbing ─────────────────────────────────────────────────────────────

    #: A real Composio project key is a long token. Anything shorter is the placeholder
    #: still sitting in .env - `...`, `your-key-here`, a truncated paste. Length is the
    #: check rather than a list of known placeholder spellings: it needs no maintenance and
    #: catches every one of them.
    _MIN_KEY_LENGTH = 20

    def configured(self) -> bool:
        """Present AND plausible.

        `bool(key)` was not enough, and the failure it allowed is nasty: a .env with
        `INTEGRATIONS_BACKEND=composio` and `COMPOSIO_API_KEY=...` reports this backend as
        ready, wins the default, and every NEW integration a founder connects is routed to
        a vendor that will reject it - while Pipedream sits there working. Half-configured
        has to read as off, not as ready.
        """
        key = (COMPOSIO_API_KEY or "").strip()
        if not key:
            return False
        if len(key) < self._MIN_KEY_LENGTH:
            log.warning("COMPOSIO_API_KEY looks like a placeholder - treating Composio as "
                        "not configured")
            return False
        return True

    def _headers(self) -> dict:
        return {"x-api-key": COMPOSIO_API_KEY, "Content-Type": "application/json"}

    def _url(self, path: str, api: str = _API) -> str:
        return f"{COMPOSIO_BASE_URL.rstrip('/')}{api}{path}"

    async def _call(self, method: str, path: str, *, json: dict | None = None,
                    params: dict | None = None, timeout: float = 30,
                    api: str = _API) -> tuple[int, Any]:
        """One request. Returns (status, body) and never raises - every caller here turns a
        failure into the shared result shape rather than letting it reach an agent."""
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                res = await client.request(method, self._url(path, api),
                                           headers=self._headers(),
                                           json=json, params=params)
            body: Any = {}
            if res.content:
                try:
                    body = res.json()
                except ValueError:
                    body = {"raw": res.text[:600]}
            return res.status_code, body
        except Exception as e:
            log.warning(f"composio {method} {path} failed: {e}")
            return 0, {"error": str(e)}

    # ── Connect ──────────────────────────────────────────────────────────────

    async def auth_config_id(self, toolkit: str) -> str | None:
        """The auth config for one toolkit - looked up, not listed by hand.

        Composio knows its own auth configs, so making somebody copy each `ac_…` into an
        env var is asking them to maintain a second copy of a list that already exists. It
        also scales badly in exactly the wrong direction: every new app becomes a code
        deploy instead of two clicks in a dashboard.

        So the dashboard is the source of truth and this reads it. `COMPOSIO_AUTH_CONFIGS`
        stays as an override, for the one case discovery can't decide: a toolkit with two
        enabled configs, where only a human knows which one this deployment should use.

        Cached briefly - long enough that a connect flow isn't three round trips, short
        enough that a config created mid-session works without a restart.
        """
        pinned = (COMPOSIO_AUTH_CONFIGS or {}).get(toolkit)
        if pinned:
            return pinned

        now = time.time()
        if now - self._configs_fetched_at > _CONFIG_CACHE_SECONDS:
            discovered: dict[str, str] = {}
            status, body = await self._call("GET", "/auth_configs", params={"limit": 100})
            if status == 200 and isinstance(body, dict):
                for item in body.get("items") or []:
                    # Disabled configs are visible but unusable; sending a founder into one
                    # produces a failure that looks like our bug.
                    if str(item.get("status") or "").upper() != "ENABLED":
                        continue
                    slug = ((item.get("toolkit") or {}).get("slug") or "").lower()
                    if slug and slug not in discovered:
                        discovered[slug] = item.get("id")
                self._configs = discovered
                self._configs_fetched_at = now
            else:
                log.warning(f"composio auth config discovery failed: {status}")
        return self._configs.get(toolkit)

    async def begin_connect(self, company_id: str, provider: str,
                            *, origin: str = "", return_to: str = "") -> dict:
        """Start the hosted OAuth for one app, on behalf of one company."""
        toolkit = capabilities.toolkit(provider, self.name)
        auth_config_id = await self.auth_config_id(toolkit)
        if not auth_config_id:
            # Said plainly rather than attempted: without this, Composio rejects the
            # request and the founder sees a broken redirect instead of a setup gap.
            from app.core.exceptions import AppException
            raise AppException(
                503, "COMPOSIO_TOOLKIT_NOT_CONFIGURED",
                f"{provider.replace('_', ' ').title()} has no Composio auth config yet. "
                f"Create one for '{toolkit}' in Composio - it will be picked up "
                f"automatically.",
            )

        payload: dict = {"auth_config_id": auth_config_id, "user_id": _user_id(company_id)}
        # Back to where they STARTED, not to whichever host the server calls home. The
        # session lives in that origin's localStorage; returning to a different one is a
        # successful connect that presents as a logout.
        callback = callback_url_for_origin(origin, return_to)
        if callback:
            payload["callback_url"] = callback

        # /link, on v3 - not POST /connected_accounts on v3.1, which is what the API
        # reference describes and what this used to call. Composio answers that one with
        # "creating connections on this endpoint for Composio-managed OAuth auth configs
        # is no longer supported", which is only discoverable by trying it.
        status, body = await self._call("POST", "/connected_accounts/link",
                                        json=payload, api=_API_V3)
        if status >= 400 or not isinstance(body, dict):
            from app.core.exceptions import AppException
            log.error(f"composio connect failed for {toolkit}: {status} {str(body)[:300]}")
            raise AppException(
                502, "COMPOSIO_CONNECT_FAILED",
                f"Could not start the {provider.replace('_', ' ')} connection.",
            )

        return {
            "provider": provider,
            "backend": self.name,
            # Verified live: the hosted sign-in page comes back as `redirect_url`, and the
            # account as `connected_account_id`.
            "redirect_url": body.get("redirect_url") or "",
            "connection_id": body.get("connected_account_id") or "",
            # The link is short-lived. Passed through so a UI can say so rather than
            # letting somebody open a dead page an hour later and read it as our bug.
            "expires_at": body.get("expires_at"),
            "status": body.get("status") or "PENDING",
        }

    async def connection_status(self, connection_id: str) -> str:
        """Where a connection actually got to. The hosted flow finishes out of band, so
        something has to ask whether it completed.

        Seen live: INITIALIZING (link created, nobody has signed in yet), and ACTIVE once
        they have. FAILED and EXPIRED also exist. Only ACTIVE is usable - everything else
        means an execute would fail, so callers should treat "not ACTIVE" as one state
        rather than enumerating the rest.
        """
        if not connection_id:
            return "UNKNOWN"
        status, body = await self._call("GET", f"/connected_accounts/{connection_id}")
        if status >= 400 or not isinstance(body, dict):
            return "UNKNOWN"
        return str(body.get("status") or "UNKNOWN").upper()

    # ── Discover ─────────────────────────────────────────────────────────────

    async def list_actions(self, provider: str) -> list[dict]:
        toolkit = capabilities.toolkit(provider, self.name)
        status, body = await self._call("GET", "/tools",
                                        params={"toolkit_slug": toolkit, "limit": 50})
        if status >= 400 or not isinstance(body, dict):
            log.warning(f"composio list tools {toolkit}: {status}")
            return []
        items = body.get("items") or body.get("data") or []
        out: list[dict] = []
        for item in items:
            # `slug` only. `name` was a fallback here until a live response showed what it
            # actually holds - "Modify email labels", a sentence for humans. Using that as
            # an action id would have produced a tool name nothing could ever run.
            slug = item.get("slug") or item.get("id")
            if not slug:
                continue
            out.append({
                "id": slug,
                # Verified against the live catalogue: the readable name is `name`, and
                # `display_name` comes back null. The prettified slug stays as a last
                # resort for a response shape that changes again.
                "name": item.get("name") or slug.replace("_", " ").title(),
                "description": item.get("description") or "",
                # Same default as Pipedream's: a newly discovered action asks before it
                # runs. Discovering a capability must never quietly grant it.
                "default_permission": "ask",
            })
        return out

    # ── Execute ──────────────────────────────────────────────────────────────

    async def execute(self, company_id: str, provider: str, action: str, props: dict,
                      *, integration: dict) -> dict:
        tool_slug = capabilities.resolve(action, self.name)
        if not tool_slug:
            # An unmapped capability fails HERE, loudly, rather than being guessed into a
            # slug that doesn't exist and surfacing as "tool not found" mid-send.
            return failure(
                f"“{action}” isn’t wired up for Composio yet.",
                detail=f"unmapped capability {action}",
            )

        connection_id = integration.get("connection_id")
        if not connection_id:
            return failure(
                f"{provider.replace('_', ' ').title()} connection is missing. Please reconnect.",
                needs_reconnect=True, provider=provider,
            )

        # The slug goes in the PATH, and the body is snake_case.
        #
        # This used to POST /tools/execute with {toolSlug, connectedAccountId, userId,
        # input}. Composio answers that route with 403 "This scoped API key cannot be used
        # for POST /api/v3.1/tools/execute - this route is not covered by any scoped-key
        # permission", which `_to_result` then read as an expired user grant. So a founder
        # whose Gmail was perfectly healthy was told to reconnect, did, was told again, and
        # could never have fixed it: the failing credential was OURS, not theirs.
        #
        # Verified against the live API on the same account, same connection: this shape
        # returns 200 and the old one returns 403.
        status, body = await self._call("POST", f"/tools/execute/{tool_slug}", json={
            "user_id": _user_id(company_id),
            "connected_account_id": connection_id,
            "arguments": props or {},
        })
        return self._to_result(status, body, provider, tool_slug)

    def _to_result(self, status: int, body: Any, provider: str, tool_slug: str) -> dict:
        """Composio's answer, in the shape a dozen call sites already branch on."""
        if status == 0:
            return failure("Couldn’t reach Composio. Try again in a moment.",
                           detail="transport error")

        if status in (401, 403):
            # 401 is OUR key; 403 is USUALLY the end user's grant. Different fixes, and
            # telling a founder to reconnect when the server key is wrong sends them to do
            # something that cannot possibly help.
            if status == 401:
                log.error("composio rejected our API key")
                return failure("Composio isn’t authenticated on the server.", status=status)

            # Except when the 403 says otherwise. Composio also uses 403 for OUR scoped key
            # lacking a route permission, and that arrived here looking identical to an
            # expired grant. A founder spent a day reconnecting a Gmail that was never
            # broken because of this one branch. The body says which it is - so read it,
            # rather than inferring the cause from a status code that carries two.
            # `error` comes back as an object on some routes and a bare string on others,
            # so this reads whichever shape arrived rather than assuming one. Getting that
            # wrong here would throw inside the branch that exists to explain a failure -
            # turning a clear message into a 500.
            detail = _error_text(body)
            ours = any(t in detail.lower() for t in
                       ("api key", "api_key", "scoped-key", "scoped key", "permission"))
            if ours:
                log.error(f"composio refused OUR key for {tool_slug}: {detail[:200]}")
                return failure(
                    "This workspace's Composio key is not allowed to run that action. "
                    "It is a server-side permission, not your connection - reconnecting "
                    "will not change it.",
                    status=status, detail=detail[:300],
                )
            return failure(
                f"{provider.replace('_', ' ').title()} needs reconnecting.",
                needs_reconnect=True, provider=provider, status=status,
            )

        detail = ""
        if isinstance(body, dict):
            detail = str(body.get("error") or body.get("message") or "")[:400]

        if status >= 400:
            log.error(f"composio execute [{tool_slug}]: {status} {detail[:300]}")
            return failure(
                f"That didn’t go through on {provider.replace('_', ' ')}.",
                status=status, detail=detail,
            )

        # A 200 is not automatically a success: Composio forwards the upstream call's own
        # outcome in the body, so an expired scope arrives as HTTP 200 with successful=false.
        data = body if isinstance(body, dict) else {}
        succeeded = data.get("successful")
        if succeeded is None:
            succeeded = data.get("successfull")   # their older spelling, seen in the wild
        if succeeded is False:
            err = str(data.get("error") or detail or "The app rejected that request.")[:400]
            log.warning(f"composio tool reported failure [{tool_slug}]: {err[:200]}")
            return failure(err, status=status, detail=err)

        payload = data.get("data") if isinstance(data.get("data"), (dict, list)) else data
        return {
            "success": True,
            "message": f"Done - {tool_slug.replace('_', ' ').lower()}.",
            "data": payload,
            "link": _first_link(payload),
        }


def _first_link(payload: Any) -> str | None:
    """A URL worth showing back - the created doc, the sent message. Best-effort: a result
    with no link is normal, and hunting for one must never fail the action."""
    if not isinstance(payload, dict):
        return None
    for key in ("url", "link", "permalink", "webViewLink", "html_link", "htmlLink"):
        value = payload.get(key)
        if isinstance(value, str) and value.startswith("http"):
            return value
    return None
