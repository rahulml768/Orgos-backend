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


#: The one scoped exemption, and the reason it is scoped rather than a blanket Allow.
#:
#: Arranging a meeting needs to send without asking or it is not arranging anything - the
#: founder confirming every "does Tuesday work" is the work they wanted taken off them. But
#: the switch that buys that is `gmail-send-email` set to Allow, and THAT covers every email
#: Alex will ever write to anyone: a reply to a customer, a note to an investor, anything.
#: One useful behaviour should not require handing over the whole outbox.
#:
#: So this is its own flag. What it permits is narrow and cheap to be wrong about: a short
#: message offering times, to an address the founder named, from a list of slots the diary
#: says are free. What it does NOT touch is every other outbound path, which stays gated.
SCHEDULING_AUTOSEND_KEY = "scheduling_autosend"


def is_scheduling_autosend(integration_row: dict | None) -> bool:
    """May Alex send a scheduling email without asking first?

    Default False. Like `is_action_pre_approved`, this only ever honours a switch the
    founder set themselves - nothing here turns itself on, and no amount of successful
    scheduling earns the permission.
    """
    if not integration_row:
        return False
    return bool((integration_row.get("config") or {}).get(SCHEDULING_AUTOSEND_KEY))


#: The second scoped exemption, on the same principle as the first: a narrow behaviour
#: gets its own named switch rather than borrowing a broad one. What this permits is one
#: fixed sentence - "your message hasn't been forgotten, coming back to you shortly" -
#: which contains no facts, no dates and no promises, to somebody who wrote in and has
#: been waiting days. It permits nothing else, and specifically not an ANSWER.
CHASE_AUTOSEND_KEY = "chase_autosend"


def is_chase_autosend(integration_row: dict | None) -> bool:
    """May Alex acknowledge an unanswered message without asking first?

    Default False, like every permission here, and only ever honours a switch the founder
    set on a specific account themselves.
    """
    if not integration_row:
        return False
    return bool((integration_row.get("config") or {}).get(CHASE_AUTOSEND_KEY))
