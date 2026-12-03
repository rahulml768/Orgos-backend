import re

import httpx
from app.core.config import (
    PIPEDREAM_CLIENT_ID,
    PIPEDREAM_CLIENT_SECRET,
    PIPEDREAM_PROJECT_ID,
    PIPEDREAM_ENVIRONMENT,
    FRONTEND_URL,
    is_our_origin,
)
from app.data.integration_catalog import (
    CONNECTOR_CATALOG,
    EXTERNAL_TOOLS,
    FALLBACK_ACTIONS,
    catalog_entry_for,
)
from app.repositories.integration_repository import IntegrationRepository
from app.core.logger import get_logger
from app.core.exceptions import AppException

log = get_logger(__name__)

#: Provider -> path segment of our own authorize endpoint. Mirrors OWN_OAUTH in the
#: frontend's lib/integrations/connect.ts; these never get a backend connection.
_OWN_OAUTH = {"google_calendar": "google-calendar", "google_ads": "google-ads",
              "twitter": "x", "x": "x"}

#: Config keys that hold a credential and never leave the server.
_SECRET_KEY = re.compile(r"token|secret|verifier|password|api_key", re.I)

#: Providers whose data is read only through Pipedream's proxy.
_PIPEDREAM_ONLY = {"google_analytics", "google_search_console"}

PIPEDREAM_API = "https://api.pipedream.com/v1"


def _plain_description(text: str) -> str:
    """A catalogue description as a person reads it: no "[See the documentation](url)" tail,
    no markdown emphasis or code ticks - they rendered as raw ** and ` in the actions list."""
    import re
    t = re.sub(r"\[See the [^\]]*\]\([^)]*\)", "", text or "", flags=re.I)   # doc pointers
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)          # other links: keep their words
    t = re.sub(r"\*\*([^*]+)\*\*", r"\1", t).replace("`", "")
    return re.sub(r"\s+", " ", t).strip()


def _forget_prompt_snapshot(company_id: str) -> None:
    """Drop Alex's cached prompt, because what is connected just changed.

    Reported from the running product: the founder clicked Connect Gmail, completed the
    OAuth, came back to the chat - and was told Gmail was not connected. Nothing had
    failed. Alex's system prompt carries the connected-tools list and is cached for two
    minutes, so for those two minutes she was answering from the state of the world
    BEFORE the thing the founder had just done.

    That is the worst possible moment to be stale. Connecting a tool is an act the user
    performs specifically so the next sentence they type will work, and being told it did
    not happen teaches them not to trust the connect flow at all. Everything else in the
    snapshot can be two minutes old; this cannot.

    Best-effort and import-local: a cache that could not be cleared must not fail the
    connection that was actually saved.
    """
    try:
        from app.agents.ceo.agent import _invalidate_snapshot
        _invalidate_snapshot(company_id)
    except Exception as e:
        log.debug(f"prompt snapshot not cleared for {company_id}: {e}")


class IntegrationService:

    def __init__(self):
        self._repo = IntegrationRepository()

    def _pd_headers(self, token: str) -> dict:
        return {
            "Authorization": f"Bearer {token}",
            "x-pd-environment": PIPEDREAM_ENVIRONMENT,
        }

    async def _get_pipedream_token(self) -> str:
        if not all([PIPEDREAM_CLIENT_ID, PIPEDREAM_CLIENT_SECRET, PIPEDREAM_PROJECT_ID]):
            raise AppException(
                503,
                "PIPEDREAM_NOT_CONFIGURED",
                "Pipedream is not configured on the server",
            )
        async with httpx.AsyncClient(timeout=20) as client:
            res = await client.post(
                f"{PIPEDREAM_API}/oauth/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": PIPEDREAM_CLIENT_ID,
                    "client_secret": PIPEDREAM_CLIENT_SECRET,
                },
            )
            if res.status_code >= 400:
                log.error(f"Pipedream OAuth failed: {res.status_code} {res.text[:300]}")
                raise AppException(
                    502,
                    "PIPEDREAM_AUTH_FAILED",
                    "Failed to authenticate with Pipedream",
                )
            return res.json()["access_token"]

    async def begin_connect(self, company_id: str, provider: str,
                            *, origin: str = "", return_to: str = "") -> dict:
        """Start an OAuth flow through whichever backend NEW connections use.

        The two vendors hand back different things - Pipedream a token for its frontend
        SDK, Composio a URL to redirect to - so the caller gets a labelled dict and decides
        from `backend` which path to take, rather than this pretending they are the same.
        """
        from app.integrations import registry
        # OURS, NEVER A BACKEND'S. These providers are authorised by our own OAuth client
        # and called directly; a Composio or Pipedream account for one would be a second,
        # parallel connection that nothing publishes through. The frontend already sends
        # them to /integrations/<path>/authorize - this refuses any caller that does not.
        own = _OWN_OAUTH.get((provider or "").strip().lower())
        if own:
            raise AppException(
                400, "OWN_OAUTH",
                f"{provider} connects through Agentra directly - start it from "
                f"/integrations/{own}/authorize, not the integrations backend.")
        # Analytics and Search Console: our own Google consent once it is switched on.
        from app.services.analytics import google_site_data_oauth_service as site_data
        if (provider or "").strip().lower() in site_data.SCOPES and site_data.configured():
            return {"backend": "own", "own_path": site_data.PATH, "provider": provider}
        backend = registry.default_backend()
        # Otherwise read through Pipedream's proxy and nothing else (analytics_reports_service), so a
        # connection made anywhere else is one the reports cannot use. Connected where they
        # are read, whenever Pipedream has keys - whatever new connections default to.
        if (provider or "").strip().lower() in _PIPEDREAM_ONLY and "pipedream" in registry.available():
            backend = "pipedream"
        if backend != "pipedream":
            result = await registry.get(backend).begin_connect(
                company_id, provider, origin=origin, return_to=return_to)
            return {**result, "backend": backend}
        return {**await self.create_connect_token(company_id, provider, origin=origin),
                "backend": "pipedream"}

    async def create_connect_token(self, company_id: str, provider: str, *, origin: str = "") -> dict:
        """Create a short-lived Pipedream Connect token for the frontend SDK."""
        token = await self._get_pipedream_token()
        async with httpx.AsyncClient(timeout=20) as client:
            res = await client.post(
                f"{PIPEDREAM_API}/connect/{PIPEDREAM_PROJECT_ID}/tokens",
                headers=self._pd_headers(token),
                json={
                    "external_user_id": company_id,
                    # The page the pop-up opens from has to be listed, or Pipedream refuses
                    # it: this was localhost only, so the flow could not run on the live site.
                    "allowed_origins": list(dict.fromkeys([
                        *([origin.rstrip("/")] if is_our_origin(origin) else []),
                        FRONTEND_URL.rstrip("/"),
                        "http://localhost:3000",
                        "http://127.0.0.1:3000",
                    ])),
                    "app": provider,
                },
            )
            if res.status_code >= 400:
                detail = res.text[:400]
                log.error(f"Pipedream connect token failed for {provider}: {res.status_code} {detail}")
                raise AppException(
                    502,
                    "PIPEDREAM_CONNECT_FAILED",
                    f"Could not start {provider} connection. Check Pipedream app slug and credentials.",
                )
            data = res.json()
            return {
                "token": data["token"],
                "connect_link_url": data.get("connect_link_url", ""),
                "provider": provider,
            }

    def get_catalog(self) -> dict:
        return {
            "connectors": CONNECTOR_CATALOG,
            "external_tools": EXTERNAL_TOOLS,
        }

    async def list_provider_actions(self, provider: str) -> list[dict]:
        """The actions a founder can allow or block for a connector - only ones that run.

        The list is Pipedream's public catalogue, but connections run through the backend the
        deployment uses. On Composio an action with no mapping fails when an agent calls it,
        so listing it with an Allow switch promised work that could not happen. Providers we
        sign in to ourselves (X, Google Ads/Calendar/Analytics/Search Console) run through
        our own clients and keep their list.
        """
        actions = await self._catalogue_actions(provider)
        from app.integrations import registry
        from app.integrations.actions import resolve
        from app.utils.provider_utils import normalize_provider
        own = {"twitter", "x", "google_ads", "google_calendar", "google_analytics",
               "google_search_console"}
        if normalize_provider(provider) not in own and registry.default_backend() == "composio":
            runnable = [a for a in actions if resolve(a["id"], "composio")]
            if len(runnable) < len(actions):
                log.info(f"actions {provider}: {len(runnable)} of {len(actions)} run on composio")
            actions = runnable
        return [{**a, "description": _plain_description(a.get("description") or "")} for a in actions]

    async def _catalogue_actions(self, provider: str) -> list[dict]:
        entry = catalog_entry_for(provider)
        app_slug = (entry or {}).get("pipedream_app") or provider
        fallback = (
            FALLBACK_ACTIONS.get(app_slug)
            or FALLBACK_ACTIONS.get(provider)
            or []
        )

        try:
            token = await self._get_pipedream_token()
            async with httpx.AsyncClient(timeout=25) as client:
                res = await client.get(
                    f"{PIPEDREAM_API}/connect/{PIPEDREAM_PROJECT_ID}/actions",
                    headers=self._pd_headers(token),
                    params={"app": app_slug, "limit": 50, "registry": "public"},
                )
            if res.status_code == 200:
                body = res.json()
                items = body.get("data") or body.get("actions") or []
                if items:
                    actions = []
                    for item in items:
                        action_id = item.get("key") or item.get("id")
                        if not action_id:
                            continue
                        actions.append({
                            "id": action_id,
                            "name": item.get("name") or action_id.replace("-", " ").title(),
                            "description": item.get("description") or "",
                            "default_permission": "ask",
                        })
                    if actions:
                        return actions
            else:
                log.warning(
                    f"Pipedream list actions {app_slug}: {res.status_code} {res.text[:200]}"
                )
        except AppException:
            raise
        except Exception as e:
            log.warning(f"Pipedream actions fetch failed for {app_slug}: {e}")

        return fallback

    def save_integration(
        self,
        company_id: str,
        department_id: str | None,
        provider: str,
        account_id: str,
        backend: str | None = None,
    ) -> dict:
        from app.utils.provider_utils import normalize_provider
        from app.integrations import registry
        canonical = normalize_provider(provider)
        backend = backend or registry.default_backend()

        # WHICH account this is, before anything is written.
        #
        # The row's key is (company_id, provider, account_ref) and this never filled the
        # last part, so every connection of a given provider landed on the same row. A
        # founder connecting a second Gmail did not get a second account: they overwrote
        # the first one's connection_id while its `config.addresses` stayed behind, so
        # `find_by_address` went on returning that row for an address the new connection
        # cannot send as - and the reply left from the wrong mailbox, which is the exact
        # failure the whole reply-identity step exists to prevent.
        #
        # The multi-account machinery was already here - account_ref, get_accounts,
        # find_by_address, set_primary - waiting on this one value.
        account_ref = self._account_ref_for(company_id, canonical, account_id, backend)
        existing = (self._repo.get_account(company_id, canonical, account_ref)
                    if account_ref else
                    self._repo.get_by_company_and_provider(company_id, canonical))
        # Stamp which backend this connection was made through. Everything that later runs
        # an action reads this rather than the current default, so a workspace keeps
        # working where it was connected even after the default moves.
        config = {
            "pipedream_external_user_id": company_id,
            registry.BACKEND_KEY: backend,
        }
        if existing and existing.get("config"):
            config = {**existing["config"], **config}
        record = {
            "company_id": company_id,
            "department_id": department_id,
            "provider": canonical,
            "status": "connected",
            "connection_id": account_id,
            "config": config,
        }
        if account_ref:
            record["account_ref"] = account_ref
            # ALWAYS written, never left out.
            #
            # The column defaults to true, so omitting it does not mean "not the default" -
            # it means "the default", and the partial unique index permitting one primary
            # per provider then rejects the insert. That surfaced as a 500 on save and, in
            # the browser, as "Could not start that connection": Add another appeared to do
            # nothing at all, because the failure was two layers below the button.
            #
            # Reconnecting keeps whatever the account already was; a genuinely new account
            # is the default only when it is the first. Moving the default is a decision,
            # and making it silently would re-point every existing caller at a mailbox
            # nobody chose.
            #
            # A new account takes the default only when no LIVE account holds it. A default
            # left on a disconnected mailbox protects nothing and breaks every caller that
            # reads "the" Gmail - measured: the founder disconnected one mailbox to connect
            # another, and the new one could never be saved, because the dead row still held
            # the single primary slot. That row is demoted first: the partial unique index
            # would reject the new primary otherwise.
            if existing:
                record["is_primary"] = bool(existing.get("is_primary"))
            else:
                others = self._repo.get_accounts(company_id, canonical)
                live_default = any(o.get("is_primary") and o.get("status") == "connected"
                                   for o in others)
                record["is_primary"] = not live_default
                if record["is_primary"] and others:
                    self._repo.clear_primary(company_id, canonical)
        saved = self._repo.upsert(record)
        _forget_prompt_snapshot(company_id)
        return saved

    def _account_ref_for(self, company_id: str, provider: str, account_id: str,
                         backend: str) -> str:
        """Which account this connection IS, asked of the provider rather than assumed.

        The identity has to come from the account itself, because the two things that can
        happen here are indistinguishable from the callback alone: a founder reconnecting
        the Gmail they already had, and a founder adding a second one. Keyed on the
        account's own address, the first updates its row and the second creates one - which
        is what each of them means.

        Returns "" when the provider offers no way to ask. That is today's behaviour for
        every provider except Gmail, and changing it for all of them on the strength of one
        is how a working integration breaks for reasons nobody connects to this change.
        """
        if provider != "gmail":
            return ""

        from app.core.async_bridge import run_async_safe
        from app.integrations import registry

        # run_async_safe, not asyncio.run. This is called from an async request handler,
        # where asyncio.run raises outright - so identification never once succeeded from
        # the browser, only from scripts. Every connection made through the UI fell to the
        # fallback below, and reconcile read the same failure as "this account is dead".
        result = run_async_safe(
            registry.get(backend).execute(
                company_id, provider, "email.profile", {},
                integration={"connection_id": account_id,
                             "config": {registry.BACKEND_KEY: backend}},
            ),
            default={}, label=f"identify {provider}",
        ) or {}
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        address = str(data.get("emailAddress") or "").strip().lower()

        if address:
            return address

        # Could not ask (a connection still INITIALIZING answers 422). Falling back to "" is
        # only safe when there is no account at all; with ANY on file - live or disconnected -
        # key on the connection itself, which is at worst an extra row and at best not a
        # silently broken one. Measured: a disconnected row (connection_id cleared) let ""
        # through, and the reconnect collided with it on the one-primary index.
        if self._repo.get_accounts(company_id, provider):
            log.warning(f"{provider}: could not identify the new account - keeping it "
                        f"separate from the accounts already on file")
            return account_id
        return ""

    def disconnect_integration(self, company_id: str, provider: str,
                               account_ref: str | None = None) -> dict | None:
        """Disconnect one account, or all of them when none is named.

        The default stays "all", which is what every existing caller means - it came from a
        screen that could only ever show one. Naming an account is what a screen that shows
        two needs, and getting it wrong disconnects a mailbox the founder never touched.
        """
        from app.utils.provider_utils import normalize_provider
        canonical = normalize_provider(provider)
        result = self._repo.disconnect(company_id, canonical, account_ref)
        if canonical == "gmail":                       # a disconnected mailbox is no longer read or used
            from app.services.inbox.gmail_inbox_sync import disable_for
            from app.services.inbox.mailbox_forget import forget_mailbox
            disable_for(company_id, account_ref=account_ref)
            try:
                forget_mailbox(company_id, account_ref)
            except Exception as e:                     # the disconnect itself has already happened
                log.warning(f"mailbox forget failed for {str(company_id)[:8]}: {e}")
        _forget_prompt_snapshot(company_id)
        return result

    def set_primary_account(self, company_id: str, provider: str,
                            account_ref: str) -> bool:
        """Move the default to another account.

        Worth a deliberate action rather than a side effect of connecting: the default is
        what every caller that did not name an account gets, so moving it silently would
        re-point Alex's sending at a mailbox nobody chose.
        """
        from app.utils.provider_utils import normalize_provider
        moved = self._repo.set_primary(company_id, normalize_provider(provider), account_ref)
        _forget_prompt_snapshot(company_id)
        return moved

    def reconcile_accounts(self, company_id: str, provider: str) -> dict:
        """Finish connections that were saved before their OAuth had happened.

        Composio's flow LEAVES the page: the browser goes to a hosted sign-in and comes
        back later, by which time the function that started it is gone. So the row is
        written before the redirect, on the only id available - and at that moment the
        account is INITIALIZING. It cannot say which Google account it is, because nobody
        has signed in yet.

        Nothing ever came back to ask again, which is why five connections sat in
        INITIALIZING against one row on file. For a single account that was invisible; the
        row already existed and kept working. For a second account it is fatal - it is
        stored under its connection id with no address and no send-as list, so
        `find_by_address` cannot see it and Alex can never reply from that mailbox.

        Run when the founder returns to the screen, which is exactly when the sign-in has
        either happened or been abandoned.
        """
        from app.utils.provider_utils import normalize_provider
        from app.integrations import registry

        canonical = normalize_provider(provider)
        fixed = 0
        for row in self._repo.get_accounts(company_id, canonical):
            account_ref = row.get("account_ref") or ""
            # Rows filed under a CONNECTION ID and legacy rows filed under "" are both
            # unfinished identities.  Empty used to be skipped because a failed lookup
            # marked a working connection expired; this method no longer marks anything
            # on lookup failure, so skipping it now only leaves a connected Gmail that
            # cannot be selected for inbox reads or scheduling autosend.  A real address
            # is already identified and needs nothing.
            if account_ref and not account_ref.startswith("ca_"):
                continue
            connection_id = row.get("connection_id")
            if not connection_id:
                continue
            backend = registry.backend_for(row)
            identified = self._account_ref_for(company_id, canonical, connection_id, backend)
            if not identified or "@" not in identified:
                # Left exactly as it was.
                #
                # This used to mark the row expired, which is the mistake of treating not
                # knowing as knowing: the identify call can fail because the founder has
                # not signed in yet, because Composio was briefly unreachable, or because
                # of a bug in our own calling code - and one of those actually happened,
                # turning a working Gmail into "expired" on screen.
                #
                # A connection we could not ask about is a connection we know nothing new
                # about. Saying nothing costs a row that looks unfinished until the next
                # visit; saying "expired" costs a founder their mail.
                continue

            # is_primary carried over deliberately: it defaults to true, so leaving it out
            # would make every re-filed row a second default and the unique index would
            # reject it - the same way it rejected the second account on save.
            moving = account_ref != identified
            was_primary = bool(row.get("is_primary"))
            self._repo.upsert({**{k: v for k, v in row.items()
                                  if k in ("company_id", "provider", "department_id",
                                           "status", "connection_id", "config")},
                               # The old primary still exists at this instant. Insert its
                               # identified replacement as non-primary first or the
                               # partial unique index rejects the repair before the old
                               # row can be removed.
                               "is_primary": False if moving and was_primary else was_primary,
                               "account_ref": identified})
            # The old row is only removed once the identified one exists, so a failure
            # halfway leaves a working connection rather than none.
            if moving:
                self._repo.delete_account(company_id, canonical, account_ref)
                if was_primary:
                    self._repo.set_primary(company_id, canonical, identified)
            fixed += 1
            log.info(f"{canonical}: identified a connection as {identified}")

            try:
                from app.services.inbox.reply_identity_service import ReplyIdentityService

                if canonical == "gmail":
                    ReplyIdentityService().refresh_addresses(
                        company_id, account_ref=identified)
            except Exception as e:
                log.warning(f"could not read the send-as list for {identified}: {e}")

        if fixed:
            _forget_prompt_snapshot(company_id)
        return {"identified": fixed}

    def get_provider_accounts(self, company_id: str, provider: str) -> list[dict]:
        """Every account connected for one provider, primary first, as a screen needs it.

        Deliberately not the raw rows: `connection_id` is a credential handle and has no
        business reaching a browser.
        """
        from app.utils.provider_utils import normalize_provider

        out = []
        for row in self._repo.get_accounts(company_id, normalize_provider(provider)):
            # A disconnected account is not a connected account. Listing it under
            # "Connected accounts (1)" with the word "disconnected" underneath is the
            # screen contradicting itself, and it is what a founder sees right after
            # pressing Disconnect and concluding the button did nothing.
            if (row.get("status") or "") != "connected":
                continue
            config = row.get("config") or {}
            out.append({
                "account_ref": row.get("account_ref") or "",
                # What to call it on screen. The address the account signs in as is the
                # only label a founder recognises - "acc-2" tells them nothing about which
                # mailbox they are about to disconnect.
                "label": (row.get("account_label")
                          or config.get("primary_address")
                          or row.get("account_ref") or "Connected account"),
                "addresses": config.get("addresses") or [],
                "is_primary": bool(row.get("is_primary")),
                "status": row.get("status"),
                # A permission this account holds that the actions list cannot express.
                # It has to be HERE because the screen was otherwise wrong rather than
                # incomplete: `gmail-send-email` renders as "Ask" while scheduling mail
                # from this account goes out without asking, and a founder reading that
                # screen forms a belief about their own outbox that is false.
                "scheduling_autosend": bool(config.get("scheduling_autosend")),
            })
        return out

    def set_scheduling_autosend(self, company_id: str, provider: str,
                                account_ref: str, enabled: bool) -> dict | None:
        """Turn the scheduling permission on or off for ONE account.

        Per account rather than per workspace, because that is what it means: the founder
        is naming which mailbox may write to strangers on their behalf. Writing it to the
        provider generally would hand the same power to a work address they never
        considered.
        """
        from app.utils.provider_utils import normalize_provider

        canonical = normalize_provider(provider)
        row = self._repo.get_account(company_id, canonical, account_ref)
        if not row:
            return None
        config = {**(row.get("config") or {}), "scheduling_autosend": bool(enabled)}
        return self._repo.update(row["id"], {"config": config})

    def save_action_permissions(
        self,
        company_id: str,
        provider: str,
        permissions: dict,
    ) -> dict | None:
        from app.utils.provider_utils import normalize_provider
        canonical = normalize_provider(provider)
        return self._repo.merge_config(
            company_id,
            canonical,
            {"action_permissions": permissions},
        )

    def get_company_integrations(self, company_id: str) -> list:
        """What the browser is shown. Stored credentials stay on the server: `config` holds
        refresh tokens for the connections we authorise ourselves, and this list was
        returning the rows whole."""
        rows = self._repo.get_by_company(company_id) or []
        return [{**r, "config": {k: v for k, v in (r.get("config") or {}).items()
                                 if not _SECRET_KEY.search(k)}} for r in rows]

    def get_integration_row(self, company_id: str, provider: str) -> dict | None:
        from app.utils.provider_utils import normalize_provider
        return self._repo.get_by_company_and_provider(company_id, normalize_provider(provider))
