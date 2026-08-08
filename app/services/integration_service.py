import httpx
from app.core.config import (
    PIPEDREAM_CLIENT_ID,
    PIPEDREAM_CLIENT_SECRET,
    PIPEDREAM_PROJECT_ID,
    PIPEDREAM_ENVIRONMENT,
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

PIPEDREAM_API = "https://api.pipedream.com/v1"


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
        from app.agents.ceo_agent import _invalidate_snapshot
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
        backend = registry.default_backend()
        if backend != "pipedream":
            result = await registry.get(backend).begin_connect(
                company_id, provider, origin=origin, return_to=return_to)
            return {**result, "backend": backend}
        return {**await self.create_connect_token(company_id, provider),
                "backend": "pipedream"}

    async def create_connect_token(self, company_id: str, provider: str) -> dict:
        """Create a short-lived Pipedream Connect token for the frontend SDK."""
        token = await self._get_pipedream_token()
        async with httpx.AsyncClient(timeout=20) as client:
            res = await client.post(
                f"{PIPEDREAM_API}/connect/{PIPEDREAM_PROJECT_ID}/tokens",
                headers=self._pd_headers(token),
                json={
                    "external_user_id": company_id,
                    "allowed_origins": [
                        "http://localhost:3000",
                        "http://127.0.0.1:3000",
                    ],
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
        existing = self._repo.get_by_company_and_provider(company_id, canonical)
        # Stamp which backend this connection was made through. Everything that later runs
        # an action reads this rather than the current default, so a workspace keeps
        # working where it was connected even after the default moves.
        config = {
            "pipedream_external_user_id": company_id,
            registry.BACKEND_KEY: backend or registry.default_backend(),
        }
        if existing and existing.get("config"):
            config = {**existing["config"], **config}
        saved = self._repo.upsert({
            "company_id": company_id,
            "department_id": department_id,
            "provider": canonical,
            "status": "connected",
            "connection_id": account_id,
            "config": config,
        })
        _forget_prompt_snapshot(company_id)
        return saved

    def disconnect_integration(self, company_id: str, provider: str) -> dict | None:
        from app.utils.provider_utils import normalize_provider
        canonical = normalize_provider(provider)
        result = self._repo.disconnect(company_id, canonical)
        _forget_prompt_snapshot(company_id)
        return result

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
        return self._repo.get_by_company(company_id)

    def get_integration_row(self, company_id: str, provider: str) -> dict | None:
        from app.utils.provider_utils import normalize_provider
        return self._repo.get_by_company_and_provider(company_id, normalize_provider(provider))
