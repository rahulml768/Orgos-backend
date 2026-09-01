"""
Pipedream, behind the contract.

Deliberately a WRAPPER, not a rewrite. Everything Pipedream-specific already works and is
carrying live traffic - prop aliasing per provider, the external-user-id fallback for a
legacy connect bug, retry-on-transient-but-not-on-needs-reconnect, the error messages
tuned to say something a founder can act on. Moving that body of knowledge into a new file
would risk all of it to gain nothing: the seam is what was missing, not better Pipedream
code.

So this file is thin on purpose. When Composio has actually replaced a path, the
corresponding Pipedream code can be deleted outright rather than ported.
"""

from __future__ import annotations

from app.core.config import (
    PIPEDREAM_CLIENT_ID,
    PIPEDREAM_CLIENT_SECRET,
    PIPEDREAM_PROJECT_ID,
)
from app.core.logger import get_logger
from app.integrations import actions as capabilities
from app.integrations.base import ToolProvider, failure

log = get_logger(__name__)


class PipedreamProvider(ToolProvider):

    name = "pipedream"

    def configured(self) -> bool:
        return all([PIPEDREAM_CLIENT_ID, PIPEDREAM_CLIENT_SECRET, PIPEDREAM_PROJECT_ID])

    async def begin_connect(self, company_id: str, provider: str,
                            *, origin: str = "", return_to: str = "") -> dict:
        from app.services.integrations.integration_service import IntegrationService
        return await IntegrationService().create_connect_token(company_id, provider)

    async def list_actions(self, provider: str) -> list[dict]:
        from app.services.integrations.integration_service import IntegrationService
        return await IntegrationService().list_provider_actions(provider)

    async def execute(self, company_id: str, provider: str, action: str, props: dict,
                      *, integration: dict) -> dict:
        resolved = capabilities.resolve(action, self.name)
        if not resolved:
            return failure(
                f"“{action}” isn’t wired up for Pipedream yet.",
                detail=f"unmapped capability {action}",
            )
        from app.services.integrations.integration_action_service import IntegrationActionService
        # The existing service re-resolves the integration and re-checks permissions. That
        # is one redundant read on a path that makes a network call anyway, and it keeps
        # this a pure wrapper - the day Pipedream is deleted, nothing of its policy is
        # stranded in here.
        return await IntegrationActionService().execute(company_id, provider, resolved, props)
