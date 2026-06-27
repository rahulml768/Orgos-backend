"""
Action audit trail — every workflow step, approval, and key agent action is logged.

Workflows are durable: state lives in workflow_runs.state JSON. This service adds
an append-only human-readable trail and supports reversing a small set of actions.
"""

from __future__ import annotations

from app.repositories.audit_repository import AuditRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class AuditService:

    def __init__(self) -> None:
        self._repo = AuditRepository()

    def log(
        self,
        company_id: str,
        action_type: str,
        summary: str,
        *,
        actor_type: str = "system",
        actor_id: str | None = None,
        actor_name: str | None = None,
        entity_type: str | None = None,
        entity_id: str | None = None,
        payload: dict | None = None,
        reversible: bool = False,
        workflow_run_id: str | None = None,
        department_id: str | None = None,
    ) -> dict | None:
        row = {
            "company_id": company_id,
            "actor_type": actor_type,
            "actor_id": actor_id,
            "actor_name": actor_name,
            "action_type": action_type,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "summary": (summary or action_type)[:500],
            "payload": payload or {},
            "reversible": reversible,
            "workflow_run_id": workflow_run_id,
            "department_id": department_id,
        }
        saved = self._repo.insert(row)
        if saved:
            log.debug(f"audit[{action_type}] {summary[:80]}")
        return saved

    def list_actions(
        self,
        company_id: str,
        *,
        workflow_run_id: str | None = None,
        entity_type: str | None = None,
        entity_id: str | None = None,
        limit: int = 100,
    ) -> list:
        return self._repo.list_for_company(
            company_id,
            workflow_run_id=workflow_run_id,
            entity_type=entity_type,
            entity_id=entity_id,
            limit=limit,
        )

    def reverse(self, company_id: str, audit_id: str, *, actor_name: str = "user") -> dict:
        """Reverse a logged action when supported (e.g. task creation)."""
        entry = self._repo.get_by_id(audit_id, company_id)
        if not entry:
            raise ValueError("Audit entry not found")
        if entry.get("reversed_at"):
            raise ValueError("Already reversed")
        if not entry.get("reversible"):
            raise ValueError("This action cannot be reversed")

        action_type = entry.get("action_type") or ""
        payload = entry.get("payload") or {}
        result: dict = {"status": "reversed", "original_action": action_type}

        if action_type == "task_created":
            task_id = payload.get("task_id") or entry.get("entity_id")
            if task_id:
                from app.repositories.task_repository import TaskRepository
                TaskRepository().update(task_id, company_id, {"status": "cancelled"})
                result["task_id"] = task_id
                result["task_status"] = "cancelled"
        else:
            raise ValueError(f"Reversal not implemented for '{action_type}'")

        reversal = self.log(
            company_id,
            "action_reversed",
            f"Reversed: {entry.get('summary', action_type)}",
            actor_type="user",
            actor_name=actor_name,
            entity_type="audit_entry",
            entity_id=audit_id,
            payload={"reversed_audit_id": audit_id, "result": result},
            workflow_run_id=entry.get("workflow_run_id"),
            department_id=entry.get("department_id"),
        )
        if reversal:
            self._repo.mark_reversed(audit_id, company_id, reversal["id"])
        return {**result, "reversal_id": (reversal or {}).get("id")}
