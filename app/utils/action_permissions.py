"""Resolve company-level action permissions (allow / ask / remove)."""

from __future__ import annotations

VALID_PERMISSIONS = frozenset({"allow", "ask", "remove"})


def _permission_aliases(action_name: str) -> list[str]:
    """Generate lookup keys for stored permissions (supports legacy snake_case ids)."""
    keys = [action_name]
    normalized = action_name.lower().strip()
    keys.append(normalized)
    keys.append(normalized.replace("-", "_"))

    if "-" in normalized:
        parts = normalized.split("-")
        if len(parts) > 1:
            tail = parts[1:]
            keys.append("_".join(tail))
            keys.append("-".join(tail))

    # de-dupe preserving order
    seen: set[str] = set()
    out: list[str] = []
    for k in keys:
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def get_action_permission(
    integration_row: dict | None,
    action_name: str,
    default: str = "ask",
) -> str:
    if not integration_row:
        return default

    perms = (integration_row.get("config") or {}).get("action_permissions") or {}
    for key in _permission_aliases(action_name):
        val = perms.get(key)
        if val in VALID_PERMISSIONS:
            return val
    return default


def is_action_blocked(integration_row: dict | None, action_name: str) -> bool:
    return get_action_permission(integration_row, action_name) == "remove"


def is_action_pre_approved(integration_row: dict | None, action_name: str) -> bool:
    """Did the founder set this action to run without asking?

    "allow" was a valid value from the start, stored, and shown in the Integrations UI -
    and nothing ever read it. Only "remove" was checked, so an action set to Allow behaved
    exactly like Ask: the founder switched something on and the product quietly ignored it.

    Harmless in the sense that it failed SAFE (it asked when told not to), and corrosive in
    the sense that matters: a setting that does nothing teaches people the settings do
    nothing. The default stays "ask" - this only honours an explicit choice.
    """
    return get_action_permission(integration_row, action_name) == "allow"
