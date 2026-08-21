"""
Department discussion channels - team threads with optional @mention agent replies.
"""

from __future__ import annotations

import re

from app.repositories.discussion_repository import DiscussionRepository
from app.repositories.agent_repository import AgentRepository
from app.services.integrations import integration_gate as ig
from app.core.logger import get_logger

log = get_logger(__name__)

_MENTION = re.compile(r"@(\w+)", re.IGNORECASE)
_STATUS_HINTS = (
    "status", "report", "memory", "workflow", "live", "data", "doing", "working",
    "progress", "update", "task", "busy", "free", "idle",
)
_WORK_HINTS = (
    "write", "create", "draft", "make", "generate", "build", "design", "research",
    "analyze", "plan", "send", "post", "publish",
)


class DiscussionService:

    def __init__(self) -> None:
        self._repo = DiscussionRepository()
        self._agents = AgentRepository()

    def list_channels(self, company_id: str) -> list[dict]:
        self._ensure_default_channels(company_id)
        return self._repo.list_channels(company_id)

    def create_channel(self, company_id: str, name: str, department_id: str | None = None) -> dict:
        slug = self._slugify(name)
        existing = self._repo.find_by_slug(company_id, slug)
        if existing:
            return existing
        row = self._repo.create_channel({
            "company_id": company_id,
            "department_id": department_id,
            "slug": slug,
            "name": name.strip(),
        })
        if not row:
            raise ValueError("Could not create channel")
        return row

    def get_messages(self, company_id: str, channel_id: str) -> list[dict]:
        ch = self._repo.get_channel(channel_id, company_id)
        if not ch:
            raise ValueError("Channel not found")
        return self._repo.list_messages(channel_id, company_id)

    def list_channel_members(self, company_id: str, channel_id: str) -> list[dict]:
        ch = self._repo.get_channel(channel_id, company_id)
        if not ch:
            raise ValueError("Channel not found")
        members = [{"name": "Alex", "role": "chief_of_staff", "mention": "alex"}]
        for emp in self._employees_for_channel(company_id, ch):
            name = (emp.get("name") or "").strip()
            if not name:
                continue
            members.append({
                "id": emp.get("id"),
                "name": name,
                "role": emp.get("role"),
                "mention": name.split()[0].lower(),
            })
        return members

    def post_message(self, company_id: str, channel_id: str, content: str, *, user_name: str = "You") -> dict:
        ch = self._repo.get_channel(channel_id, company_id)
        if not ch:
            raise ValueError("Channel not found")
        text = (content or "").strip()
        if not text:
            raise ValueError("Message cannot be empty")

        user_row = self._repo.add_message({
            "channel_id": channel_id,
            "company_id": company_id,
            "sender_type": "user",
            "sender_name": user_name,
            "content": text,
        })
        if not user_row:
            raise ValueError("Could not save message")

        replies: list[dict] = []
        mentioned = self._mentioned_names(text)
        for emp in self._employees_for_channel(company_id, ch):
            name = (emp.get("name") or "").lower()
            if not name or name not in mentioned:
                continue
            reply_text = self._agent_reply(company_id, emp, text, ch)
            if not reply_text:
                continue
            row = self._repo.add_message({
                "channel_id": channel_id,
                "company_id": company_id,
                "sender_type": "employee",
                "sender_name": emp.get("name") or "Agent",
                "employee_id": emp.get("id"),
                "content": reply_text,
            })
            if row:
                replies.append(row)

        if "alex" in mentioned:
            alex_reply = self._alex_reply(company_id, text, ch)
            if alex_reply:
                row = self._repo.add_message({
                    "channel_id": channel_id,
                    "company_id": company_id,
                    "sender_type": "employee",
                    "sender_name": "Alex",
                    "content": alex_reply,
                })
                if row:
                    replies.append(row)

        return {"message": user_row, "replies": replies}

    @staticmethod
    def _mentioned_names(text: str) -> set[str]:
        return {m.group(1).lower() for m in _MENTION.finditer(text or "")}

    def _ensure_default_channels(self, company_id: str) -> None:
        existing = {c.get("slug") for c in self._repo.list_channels(company_id)}
        if "all-hands" not in existing:
            self._repo.create_channel({
                "company_id": company_id,
                "department_id": None,
                "slug": "all-hands",
                "name": "all-hands",
            })
        try:
            res = (
                self._agents._db.table("departments")
                .select("id, name")
                .eq("company_id", company_id)
                .execute()
            )
            for dept in res.data or []:
                slug = f"{self._slugify(dept.get('name') or 'team')}-general"
                if slug not in existing:
                    self._repo.create_channel({
                        "company_id": company_id,
                        "department_id": dept["id"],
                        "slug": slug,
                        "name": slug,
                    })
                    existing.add(slug)
        except Exception as e:
            log.warning(f"seed discussion channels failed: {e}")

    def _employees_for_channel(self, company_id: str, channel: dict) -> list[dict]:
        dept_id = channel.get("department_id")
        if dept_id:
            return self._agents.get_by_department(dept_id)
        out: list[dict] = []
        try:
            res = (
                self._agents._db.table("departments")
                .select("id")
                .eq("company_id", company_id)
                .execute()
            )
            for d in res.data or []:
                out.extend(self._agents.get_by_department(d["id"]))
        except Exception:
            pass
        return out

    @staticmethod
    def _wants_work_reply(text: str) -> bool:
        low = (text or "").lower()
        return any(h in low for h in _WORK_HINTS)

    @staticmethod
    def _wants_factual_reply(text: str, mode: str) -> bool:
        low = (text or "").lower()
        if DiscussionService._wants_work_reply(text):
            return False
        if mode == "status":
            return True
        return any(h in low for h in _STATUS_HINTS)

    def _factual_agent_reply(
        self, company_id: str, svc, emp_full: dict, user_text: str,
    ) -> str:
        eid = emp_full.get("id")
        if not eid:
            return ""
        low = (user_text or "").lower()
        status = svc.get_status(company_id, eid)
        if "report" in low:
            raw = svc._llm_report(emp_full, status, fast=True)[:900]
        else:
            raw = svc._format_status_reply(emp_full, status)[:900]
        return DiscussionService._sanitize_reply(company_id, emp_full, raw, user_text)

    def _agent_reply(self, company_id: str, emp: dict, user_text: str, channel: dict) -> str:
        try:
            from app.services.employee_chat_service import EmployeeChatService

            svc = EmployeeChatService()
            eid = emp.get("id")
            if not eid:
                return ""
            emp_full = svc._assert_employee(company_id, eid)
            mode = svc._message_mode(user_text)
            role = emp_full.get("role")

            missing = ig.missing_for_task(svc._integrations, company_id, user_text, role)
            if missing and ig.implies_external_execution(user_text):
                return ig.block_message(missing, emp_full.get("name"))

            # Discussions default to DB-backed status - no open-ended LLM chat.
            if self._wants_factual_reply(user_text, mode):
                return self._factual_agent_reply(company_id, svc, emp_full, user_text)

            status = svc.get_status(company_id, eid)
            base = svc._format_status_reply(emp_full, status)[:700]
            name = emp_full.get("name") or "I"
            return (
                f"{name}: I can't start new work from Discussions - use Agent Chat for that.\n\n"
                f"Here's my live status:\n{base}"
            )
        except Exception as e:
            log.warning(f"discussion agent reply failed: {e}")
            return ""

    @staticmethod
    def _sanitize_reply(company_id: str, emp: dict, reply: str, conversation_text: str) -> str:
        if not reply:
            return reply
        try:
            from app.services.employee_chat_service import EmployeeChatService
            from app.repositories.integration_repository import IntegrationRepository
            svc = EmployeeChatService()
            eid = emp.get("id")
            status = svc.get_status(company_id, eid) if eid else None
            return ig.sanitize_execution_claim(
                reply, IntegrationRepository(), company_id, conversation_text, emp.get("role"),
                has_proof=svc._has_execution_proof(status) if eid else False,
            )
        except Exception:
            return reply

    def _alex_reply(self, company_id: str, user_text: str, channel: dict) -> str:
        """Factual team snapshot from DB - no free-form LLM in discussions."""
        try:
            from app.repositories.task_repository import TaskRepository
            from app.services.workflow.workflow_service import WorkflowService

            pending = TaskRepository().count_pending(company_id)
            runs = WorkflowService().list_runs(company_id, limit=20)
            active = [
                r for r in runs
                if (r.get("status") or "") in ("running", "pending", "waiting")
            ]
            parts: list[str] = [f"Alex here - #{channel.get('name') or 'channel'}."]
            if active:
                names = ", ".join(
                    (r.get("template_slug") or r.get("template_name") or "workflow")
                    .replace("_", " ")[:40]
                    for r in active[:3]
                )
                extra = f" (+{len(active) - 3} more)" if len(active) > 3 else ""
                parts.append(f"{len(active)} active workflow(s): {names}{extra}.")
            else:
                parts.append("No active workflows right now.")
            if pending:
                parts.append(f"{pending} open task(s) on the board.")
            parts.append("Tag a specialist with @Name status for their live workload.")
            return " ".join(parts)
        except Exception as e:
            log.warning(f"alex discussion reply failed: {e}")
            return ""

    @staticmethod
    def _slugify(name: str) -> str:
        s = (name or "channel").lower().strip()
        s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
        return s or "channel"
