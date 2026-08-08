"""
The contract every integrations backend must satisfy. Add Composio - or replace both
tomorrow - by writing one of these; the services, the agents and the UI don't change.

This is the same move that made WhatsApp cheap. `PlatformAdapter` let a second chat
platform arrive as one file because the gateway spoke `InboundMessage`, not Slack. The
integrations layer never got that seam: `IntegrationActionService` IS the chokepoint every
caller already goes through, but it speaks Pipedream - its own docstring says "Dynamic
Pipedream Executor" - so swapping the vendor meant editing every caller.

Three responsibilities only, and the split matters:

  CONNECT   - hand the frontend whatever it needs to put a user through the vendor's OAuth.
  DISCOVER  - what can this provider actually do?
  EXECUTE   - run one action for one company's connected account.

Everything ELSE stays in the service above: which company, is the integration connected, is
this action blocked by the workspace's permissions, what shape the result has. Those are
policy, they are identical whoever runs the call, and a provider that re-implemented them
would be a second place for them to drift.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class ToolProvider(ABC):
    """One integrations backend (Pipedream, Composio, ...)."""

    #: Stable key used in config and stored on each integration row, so a workspace
    #: connected through one vendor keeps being executed through that vendor even after
    #: the default changes. Migrating a live connection is a re-auth, not a config flip.
    name: str = ""

    @abstractmethod
    def configured(self) -> bool:
        """Are this backend's credentials present? False must mean "off", never "broken":
        an unconfigured provider is skipped by the registry, not raised through."""

    @abstractmethod
    async def begin_connect(self, company_id: str, provider: str,
                            *, origin: str = "", return_to: str = "") -> dict:
        """Start an end-user OAuth flow for `provider` on behalf of `company_id`.

        Returns whatever the frontend needs to continue. Vendors differ here - Pipedream
        hands back a short-lived token its SDK consumes, Composio hands back a hosted URL
        to redirect to - so both shapes are allowed and both are labelled:

            {"provider": ..., "token": ...,        "connect_link_url": ...}   # sdk flow
            {"provider": ..., "redirect_url": ..., "connection_id": ...}      # hosted flow
        """

    @abstractmethod
    async def list_actions(self, provider: str) -> list[dict]:
        """What `provider` can do here: [{id, name, description, default_permission}].

        `id` is THIS vendor's action identifier, and the two vendors disagree on how to
        spell everything - `gmail-send-email` against `GMAIL_SEND_EMAIL`. That is why
        callers should ask for a capability instead; see `app/integrations/actions.py`.
        """

    @abstractmethod
    async def execute(self, company_id: str, provider: str, action: str, props: dict,
                      *, integration: dict) -> dict:
        """Run one action against an already-connected account.

        `integration` is the workspace's row for this provider, already resolved and
        already checked for permissions by the caller - the provider must not re-decide
        whether it is allowed to run, only how to run it.

        The return shape is a contract, not a suggestion: roughly a dozen call sites branch
        on these exact keys, and a provider that returns its own shape breaks all of them
        silently.

            {"success": True,  "message": str, "data": Any, "link": str | None}
            {"success": False, "error": str,           # what to show a person
             "needs_reconnect": bool,                  # True → the fix is re-auth
             "provider": str | None,                   # set when needs_reconnect
             "status": int | None, "detail": str | None}   # for logs, not for people
        """


def not_connected(provider: str) -> dict:
    """The one failure every provider produces identically, so it is written once."""
    return {
        "success": False,
        "needs_reconnect": True,
        "provider": provider,
        "error": f"{provider.replace('_', ' ').title()} is not connected yet.",
    }


def failure(error: str, *, needs_reconnect: bool = False, provider: str | None = None,
            status: int | None = None, detail: str | None = None) -> dict:
    return {
        "success": False,
        "error": error,
        "needs_reconnect": needs_reconnect,
        "provider": provider if needs_reconnect else None,
        "status": status,
        "detail": detail,
    }
