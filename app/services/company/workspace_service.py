"""Shared task workspaces - active work hub with linked chat + approvals."""

from __future__ import annotations

import re

from app.repositories.task_repository import TaskRepository
from app.repositories.approval_repository import ApprovalRepository
from app.repositories.user_repository import UserRepository
from app.core.logger import get_logger

log = get_logger(__name__)

_SLIDE_RE = re.compile(r"slide[_-]?\d", re.I)


def _clean_title(title: str) -> str:
    return re.sub(r"^\[.+?\]\s*", "", (title or "").strip()) or "Workspace"


def _slide_count(output: dict | None) -> int:
    if not output:
        return 0
    n = 0
    for a in output.get("assets") or []:
        if _SLIDE_RE.search((a.get("platform") or "")):
            n += 1
    for d in output.get("delegations") or []:
        for a in d.get("assets") or []:
            if _SLIDE_RE.search((a.get("platform") or "")):
                n += 1
    return n


_MD_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_MD_RULE = re.compile(r"^\s*[-=*_|:\s]{3,}\s*$")


def _plain_line(line: str) -> str:
    """One markdown line as the words a person reads."""
    line = re.sub(r"^\s{0,3}(#{1,6}\s+|[-*+]\s+|\d+[.)]\s+|>\s*)", "", line)
    line = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", line)          # links and images
    line = re.sub(r"(\*\*|__|\*|_|`)(?=\S)(.+?)(?<=\S)\1", r"\2", line)   # emphasis, code
    return " ".join(line.replace("**", "").split())


def _preview_text(output: dict | None, description: str | None) -> str:
    """The first readable lines of the deliverable for the Work list.

    It was the raw first 160 characters, so a table-led deliverable showed as
    '**Automation Flow** | Step | Trigger | ... |------|' - markup, not words. Table rows,
    rules and empty lines are skipped; emphasis, headings, bullets and links are unwrapped.
    """
    raw = (output or {}).get("deliverable") or description or ""
    words: list[str] = []
    for line in raw.splitlines():
        if _MD_TABLE_ROW.match(line) or _MD_RULE.match(line):
            continue
        plain = _plain_line(line)
        if plain:
            words.append(plain)
        if sum(len(w) for w in words) >= 160:
            break
    text = " ".join(words)
    return (text[:160].rstrip() + "…") if len(text) > 160 else text


class WorkspaceService:

    def __init__(self) -> None:
        self._tasks = TaskRepository()
        self._approvals = ApprovalRepository()
        self._users = UserRepository()

    def list_workspaces(
        self,
        company_id: str,
        *,
        tab: str = "active",
        rbac: dict | None = None,
        user_id: str | None = None,
    ) -> list[dict]:
        rows = self._tasks.list_workspaces(company_id, tab=tab)
        rows = self._filter_rows_by_department(rows, rbac)
        pending = self._approvals.get_by_company(company_id, status="pending")
        if rbac and user_id:
            pending = self._filter_approvals(pending, rbac, user_id)

        by_task: dict[str, list[dict]] = {}
        by_session: dict[str, list[dict]] = {}
        for a in pending:
            tid = a.get("task_id")
            if tid:
                by_task.setdefault(str(tid), []).append(a)
            sid = a.get("thread_id") or ((a.get("payload") or {}).get("chat_session_id"))
            if sid:
                by_session.setdefault(str(sid), []).append(a)

        out: list[dict] = []
        for row in rows:
            item = self._to_summary(row, by_task, by_session)
            if tab == "active" and not item["is_active"]:
                continue
            if tab == "done" and item["is_active"]:
                continue
            out.append(item)
        return out

    def get_workspace(
        self,
        company_id: str,
        workspace_id: str,
        *,
        rbac: dict | None = None,
        user_id: str | None = None,
    ) -> dict | None:
        task = self._tasks.get_by_id(workspace_id, company_id)
        if not task:
            return None
        if not self._can_access_task(task, rbac):
            return None
        approvals = self._approvals.for_workspace(
            company_id,
            task_id=workspace_id,
            chat_session_id=task.get("chat_session_id") or task.get("thread_id"),
        )
        if rbac and user_id:
            approvals = self._filter_approvals(approvals, rbac, user_id)

        self._attach_reviewer_names(approvals)
        pending = [a for a in approvals if (a.get("status") or "").lower() == "pending"]
        summary = self._to_summary(task, {}, {})
        return {
            **task,
            "workspace_title": summary["title"],
            "needs_approval": len(pending) > 0,
            "pending_approvals": pending,
            "approvals": approvals,
            "slide_count": summary["slide_count"],
            "preview": summary["preview"],
            "is_active": summary["is_active"],
        }

    def _attach_reviewer_names(self, approvals: list[dict]) -> None:
        """A decided approval stores only the reviewer's id. Coming back to a workspace
        should say who made the call, not show a uuid - so resolve the names in one hit."""
        ids = [a.get("reviewed_by_user_id") for a in approvals if a.get("reviewed_by_user_id")]
        if not ids:
            return
        names = self._users.get_display_names(ids)
        for a in approvals:
            uid = a.get("reviewed_by_user_id")
            if uid:
                a["reviewer_name"] = names.get(str(uid))

    def complete_workspace(self, company_id: str, workspace_id: str) -> dict | None:
        task = self._tasks.get_by_id(workspace_id, company_id)
        if not task:
            return None
        return self._tasks.update(workspace_id, company_id, {
            "workspace_status": "done",
            "status": "done",
        })

    def _to_summary(
        self,
        row: dict,
        by_task: dict[str, list[dict]],
        by_session: dict[str, list[dict]],
    ) -> dict:
        output = row.get("output") or {}
        tid = str(row.get("id") or "")
        sid = str(row.get("chat_session_id") or row.get("thread_id") or "")
        linked = list(by_task.get(tid, []))
        if sid:
            for a in by_session.get(sid, []):
                if a not in linked:
                    linked.append(a)
        pending = [a for a in linked if (a.get("status") or "").lower() == "pending"]
        ws = (row.get("workspace_status") or "active").lower()
        open_status = row.get("status") in ("pending", "in_progress")
        is_active = ws == "active" or open_status or len(pending) > 0
        return {
            "id": row.get("id"),
            "title": _clean_title(row.get("title") or ""),
            "department_name": row.get("department_name"),
            "assigned_to": row.get("assigned_to"),
            "status": row.get("display_status") or row.get("status"),
            "workspace_status": ws,
            "source": row.get("source") or "manual",
            "chat_session_id": row.get("chat_session_id") or row.get("thread_id"),
            "needs_approval": len(pending) > 0,
            "pending_approval_count": len(pending),
            "slide_count": _slide_count(output if isinstance(output, dict) else None),
            "preview": _preview_text(
                output if isinstance(output, dict) else None,
                row.get("description"),
            ),
            "has_deliverable": bool(
                isinstance(output, dict) and (
                    output.get("deliverable")
                    or output.get("assets")
                    or output.get("delegations")
                )
            ),
            "is_active": is_active,
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
        }

    @staticmethod
    def _filter_rows_by_department(rows: list[dict], rbac: dict | None) -> list[dict]:
        if not rbac or rbac.get("is_full_access"):
            return rows
        allowed = set(rbac.get("department_ids") or [])
        if not allowed:
            return []
        out: list[dict] = []
        for row in rows:
            dept_id = row.get("department_id")
            if dept_id and str(dept_id) in {str(x) for x in allowed}:
                out.append(row)
        return out

    @staticmethod
    def _can_access_task(task: dict, rbac: dict | None) -> bool:
        if not rbac or rbac.get("is_full_access"):
            return True
        allowed = set(rbac.get("department_ids") or [])
        if not allowed:
            return False
        dept_id = task.get("department_id")
        return bool(dept_id and str(dept_id) in {str(x) for x in allowed})

    @staticmethod
    def _filter_approvals(approvals: list[dict], rbac: dict, user_id: str) -> list[dict]:
        if rbac.get("is_full_access"):
            return approvals
        from app.services.company.rbac_service import RbacService
        rbac_svc = RbacService()
        out = []
        for a in approvals:
            stage = (a.get("approval_stage") or "ceo").lower()
            if stage == "department_authority" and a.get("assigned_to_user_id") == user_id:
                out.append(a)
            elif stage == "ceo" and rbac_svc.has_permission(rbac, "approvals.review_ceo"):
                out.append(a)
        return out
