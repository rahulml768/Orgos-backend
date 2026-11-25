"""The workspace's activity log: write one row when something happens, read them back as a feed.

Rows live in `activity_log` (migration 137). `action` is a closed list - the `activity_action`
enum - so the feed can word each one and a typo cannot invent a new kind of event.

`record` never raises. Logging is a side effect of work that matters more than the log: a task
that was created must not fail because its activity row could not be written (before the
migration has run, the table does not exist and every call is a quiet no-op).
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

# action -> (how the feed says it, the filter tab it belongs to). Mirrors the enum in 137.
ACTIONS: dict[str, tuple[str, str]] = {
    "task_created": ("created the task", "task"),
    "task_status_changed": ("changed the status of the task", "task"),
    "task_completed": ("completed the task", "task"),
    "approval_requested": ("asked for your approval of", "approval"),
    "approval_approved": ("approved", "approval"),
    "approval_rejected": ("rejected", "approval"),
    "member_invited": ("invited", "team"),
    "member_joined": ("joined the workspace", "team"),
    "invitation_cancelled": ("cancelled the invitation to", "team"),
    "department_installed": ("installed the department", "action"),
    "department_removed": ("removed the department", "action"),
    "document_created": ("created the document", "action"),
    "document_moved": ("moved the document", "action"),
    "folder_created": ("created the folder", "action"),
    "step_completed": ("finished the step", "action"),
    "step_blocked": ("got stuck on the step", "action"),
    "integration_connected": ("connected", "action"),
    "integration_disconnected": ("disconnected", "action"),
    "onboarding_completed": ("finished setting up", "action"),
    "playbook_started": ("started writing your Marketing playbook", "action"),
    "playbook_ready": ("finished your Marketing playbook", "action"),
    "playbook_failed": ("paused your Marketing playbook", "action"),
}
ACTOR_TYPES = ("human", "agent", "system")


def actions_for(kind: str | None) -> list[str]:
    """The actions a filter tab covers (all of them when there is no filter)."""
    return [a for a, (_, k) in ACTIONS.items() if not kind or k == kind]


def record(
    company_id: str | None,
    action: str,
    *,
    actor_type: str = "system",
    actor_name: str | None = None,
    actor_id: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    entity_title: str | None = None,
    department_id: str | None = None,
    metadata: dict | None = None,
) -> None:
    if not company_id or action not in ACTIONS:
        return
    try:
        supabase.table("activity_log").insert({
            "company_id": company_id,
            "department_id": department_id or None,
            "actor_type": actor_type if actor_type in ACTOR_TYPES else "system",
            "actor_id": str(actor_id) if actor_id else None,
            "actor_name": (actor_name or None),
            "action": action,
            "entity_type": entity_type,
            "entity_id": str(entity_id) if entity_id else None,
            "entity_title": (entity_title or None) and str(entity_title)[:300],
            "metadata": metadata or {},
        }).execute()
    except Exception as e:  # noqa: BLE001 - logging must never break the work it describes
        log.debug(f"activity not recorded ({action}): {e}")


def link_for(entity_type: str | None, entity_id: str | None, meta: dict) -> str | None:
    """Where clicking an entry takes the founder: the thing itself when it has a page."""
    if entity_type == "task" and entity_id:
        return f"/work/{entity_id}"
    if entity_type == "step":
        if meta.get("work_task_id"):
            return f"/work/{meta['work_task_id']}"
        if meta.get("session_id"):
            return f"/chat/{meta['session_id']}"
        return "/work"
    if entity_type == "document" and entity_id:
        # Straight into the file, not the list it sits in - the Documents page opens ?doc= in
        # its viewer.
        return f"/documents?doc={entity_id}"
    return {
        "approval": "/approvals", "document": "/documents", "folder": "/documents",
        # The playbook has its own page now; the Documents page no longer shows it.
        "playbook": "/playbook", "invitation": "/team", "department": "/departments",
        "company": "/dashboard",
    }.get(entity_type or "")


def to_event(row: dict, departments: dict[str, str]) -> dict:
    """A stored row as the feed shows it."""
    verb, kind = ACTIONS.get(row.get("action"), (str(row.get("action") or ""), "action"))
    meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    event = {
        "role": meta.get("role"),
        "link": link_for(row.get("entity_type"), row.get("entity_id"), meta),
        "id": row["id"],
        "at": row["created_at"],
        "actor": row.get("actor_name") or "Someone",
        "actor_type": row.get("actor_type") or "system",
        "verb": verb,
        "subject": row.get("entity_title") or "",
        "kind": kind,
        "department": (departments.get(row.get("department_id")) if row.get("department_id") else None)
                      or meta.get("department"),
        "detail": meta.get("detail"),
    }
    if meta.get("to"):
        event["to"] = str(meta["to"]).replace("_", " ")
    return event
