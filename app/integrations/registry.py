"""
Which backend runs a given call.

The rule that matters is the second one below, and it is what makes migrating safe:

  1. A DEFAULT, from config. `INTEGRATIONS_BACKEND=composio` switches what NEW connections
     are made through.

  2. AN EXISTING CONNECTION KEEPS ITS OWN BACKEND. The integration row records which vendor
     it was connected through, and that wins over the default forever. Flipping the default
     must never re-point a live connection at a vendor that has never seen it - Gmail
     connected via Pipedream holds a Pipedream account id, and handing that to Composio
     produces "not found" on a workspace that was working five minutes earlier.

Together those give a per-provider, per-company migration with no big-bang: turn the
default over, and workspaces move one reconnect at a time while everything else keeps
running exactly where it was.
"""

from __future__ import annotations

from app.core.config import INTEGRATIONS_BACKEND
from app.core.logger import get_logger
from app.integrations.base import ToolProvider
from app.integrations.composio import ComposioProvider
from app.integrations.pipedream import PipedreamProvider

log = get_logger(__name__)

_PROVIDERS: dict[str, ToolProvider] = {
    PipedreamProvider.name: PipedreamProvider(),
    ComposioProvider.name: ComposioProvider(),
}

#: Where a connection records the backend it was made through.
BACKEND_KEY = "integrations_backend"


def available() -> list[str]:
    """Backends whose credentials are actually present."""
    return [name for name, p in _PROVIDERS.items() if p.configured()]


def default_backend() -> str:
    """What a NEW connection should be made through.

    Falls back rather than failing: a deployment that names a backend it hasn't given keys
    to should keep working on the one it has, loudly, instead of breaking every integration
    at once.
    """
    wanted = (INTEGRATIONS_BACKEND or "").strip().lower()
    if wanted and wanted in _PROVIDERS and _PROVIDERS[wanted].configured():
        return wanted
    ready = available()
    if wanted and wanted not in ready:
        log.warning(f"INTEGRATIONS_BACKEND={wanted!r} is not configured; "
                    f"using {ready[0] if ready else 'none'}")
    return ready[0] if ready else PipedreamProvider.name


def get(name: str) -> ToolProvider:
    return _PROVIDERS.get(name) or _PROVIDERS[PipedreamProvider.name]


#: A connection this product made itself, with its own OAuth - Google Calendar is one.
#: Its row lives in the same table, but no integrations backend has ever seen it.
NATIVE_AUTH_MODE = "direct_oauth"


def is_native(integration: dict | None) -> bool:
    """Does this workspace own this connection directly, rather than through a backend?

    Google Calendar connects through our own OAuth service and writes an `integrations`
    row that looks connected to everything reading the table - but it carries no Pipedream
    or Composio account id, because neither vendor was involved. Handing that row to a
    backend produces "account not found" for a connection the founder can see working on
    their calendar page, which is about the most confusing failure available.

    The row says so itself (`config.auth_mode`), so this is read, not guessed.
    """
    config = (integration or {}).get("config") or {}
    return config.get("auth_mode") == NATIVE_AUTH_MODE


def backend_for(integration: dict | None) -> str:
    """The backend an EXISTING connection belongs to.

    Rows written before this existed carry no marker, and every one of them was made
    through Pipedream - that is the only thing there was. So a missing marker means
    Pipedream, not "use today's default", which would silently re-point every legacy
    workspace the moment the default changed.
    """
    config = (integration or {}).get("config") or {}
    return config.get(BACKEND_KEY) or PipedreamProvider.name


def provider_for(integration: dict | None) -> ToolProvider:
    return get(backend_for(integration))


def provider_for_new_connection() -> ToolProvider:
    return get(default_backend())
