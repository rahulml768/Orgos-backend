"""
Background monitoring — runs on the 30-min heartbeat.

Complements on-demand chat/workflows with continuous checks:
  • Workflow runtime over company guardrails → auto-stop
  • Stale pending approvals → owner briefing alert
  • Campaign Guardian (existing) handles live ad metrics
"""

from __future__ import annotations

from datetime import datetime, timezone, timedelta

from app.repositories.company_repository import CompanyRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.repositories.approval_repository import ApprovalRepository
from app.repositories.briefing_repository import BriefingRepository
from app.repositories.task_repository import TaskRepository
from app.repositories.department_authority_repository import DepartmentAuthorityRepository
from app.services.guardrail_service import GuardrailService
from app.core.logger import get_logger

log = get_logger(__name__)

# Don't re-email the same person about the same task more than once a day.
_REMINDER_COOLDOWN_HOURS = 24
# No due_date set, but sitting untouched this long → treat as needing a nudge too.
_STALE_TASK_DAYS = 3


class MonitoringService:

    def __init__(self) -> None:
        self._companies = CompanyRepository()
        self._workflows = WorkflowRepository()
        self._approvals = ApprovalRepository()
        self._briefings = BriefingRepository()
        self._tasks = TaskRepository()
        self._authorities = DepartmentAuthorityRepository()
        self._guardrails = GuardrailService()

    def monitor_all_companies(self) -> dict:
        totals = {"runtime_stopped": 0, "stale_alerts": 0, "task_reminders": 0}
        try:
            companies = self._companies.get_all()
        except Exception as e:
            log.warning(f"monitoring: list companies failed: {e}")
            return totals

        for c in companies:
            cid = c.get("id")
            if not cid:
                continue
            g = self._guardrails.get_guardrails(cid)
            if not g.get("monitoring_enabled", True):
                continue
            try:
                r = self.monitor_company(cid, g)
                totals["runtime_stopped"] += r.get("runtime_stopped", 0)
                totals["stale_alerts"] += r.get("stale_alerts", 0)
                totals["task_reminders"] += r.get("task_reminders", 0)
            except Exception as e:
                log.warning(f"monitoring failed for {cid}: {e}")
        return totals

    def monitor_company(self, company_id: str, guardrails: dict | None = None) -> dict:
        g = guardrails or self._guardrails.get_guardrails(company_id)
        runtime_stopped = self._stop_overtime_workflows(company_id, g)
        stale_alerts = self._alert_stale_approvals(company_id, g)
        task_reminders = self._remind_overdue_human_tasks(company_id)
        return {
            "runtime_stopped": runtime_stopped,
            "stale_alerts": stale_alerts,
            "task_reminders": task_reminders,
        }

    def _stop_overtime_workflows(self, company_id: str, guardrails: dict) -> int:
        max_min = guardrails.get("max_workflow_runtime_minutes")
        if max_min is None:
            return 0
        stopped = 0
        try:
            runs = (
                self._workflows._db.table("workflow_runs")
                .select("id, created_at, status, template_slug, state")
                .eq("company_id", company_id)
                .in_("status", ["running", "waiting_approval"])
                .limit(30)
                .execute()
                .data or []
            )
        except Exception:
            return 0

        for run in runs:
            verdict = self._guardrails.check_workflow_continue(company_id, run)
            if verdict.get("allowed"):
                continue
            if verdict.get("code") != "max_runtime":
                continue
            run_id = run.get("id")
            if not run_id:
                continue
            try:
                self._workflows.update_run(run_id, company_id, {
                    "status": "cancelled",
                    "error": verdict.get("reason"),
                })
                from app.services.audit_service import AuditService
                AuditService().log(
                    company_id,
                    "workflow_guardrail_stop",
                    verdict.get("reason", "Runtime limit"),
                    workflow_run_id=run_id,
                    entity_type="workflow_run",
                    entity_id=run_id,
                    payload={"code": "max_runtime"},
                )
                stopped += 1
                log.warning(f"[monitoring] stopped workflow {run_id}: {verdict.get('reason')}")
            except Exception as e:
                log.warning(f"monitoring stop failed {run_id}: {e}")
        return stopped

    def _alert_stale_approvals(self, company_id: str, guardrails: dict) -> int:
        hours = guardrails.get("alert_stale_approval_hours")
        if hours is None:
            return 0
        cutoff = datetime.now(timezone.utc) - timedelta(hours=float(hours))
        try:
            pending = self._approvals.get_by_company(company_id, "pending")
        except Exception:
            return 0

        stale = []
        for a in pending:
            created = a.get("created_at")
            if not created:
                continue
            try:
                dt = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
                if dt < cutoff:
                    stale.append(a)
            except Exception:
                continue

        if not stale:
            return 0

        company = self._companies.find_one(id=company_id) or {}
        owner = company.get("owner_id")
        if not owner:
            return 0

        titles = ", ".join((a.get("title") or "Approval")[:40] for a in stale[:3])
        extra = f" (+{len(stale) - 3} more)" if len(stale) > 3 else ""
        content = (
            f"⏳ {len(stale)} approval(s) waiting over {hours}h: {titles}{extra}. "
            "Review in Approvals when ready — workflows stay paused until you decide."
        )
        try:
            self._briefings.save(company_id, owner, content, approvals_count=len(stale), tasks_count=0)
            from app.services.audit_service import AuditService
            AuditService().log(
                company_id,
                "monitoring_stale_approval",
                content[:400],
                payload={"count": len(stale), "approval_ids": [a.get("id") for a in stale[:10]]},
            )
        except Exception as e:
            log.warning(f"stale approval alert failed: {e}")
            return 0
        return len(stale)

    def _remind_overdue_human_tasks(self, company_id: str) -> int:
        """Email the assignee of any workflow-linked human_task that's overdue
        (past due_date) or stale (no due_date, sitting untouched for days) —
        throttled so the same person isn't emailed more than once a day."""
        try:
            tasks = self._tasks.get_by_company(company_id)
        except Exception:
            return 0

        now = datetime.now(timezone.utc)
        candidates = []
        for t in tasks:
            if not t.get("workflow_run_id") or t.get("status") not in ("pending", "in_progress"):
                continue
            if not t.get("assigned_to"):
                continue
            is_stale = not t.get("due_date") and self._task_age_days(t, now) >= _STALE_TASK_DAYS
            if not (t.get("is_overdue") or is_stale):
                continue
            last = t.get("last_reminded_at")
            if last and not self._cooldown_elapsed(last, now):
                continue
            candidates.append(t)

        if not candidates:
            return 0

        roster = self._authorities.list_for_company(company_id)
        email_by_user = {r.get("user_id"): r.get("email") for r in roster if r.get("user_id")}
        name_by_user = {
            r.get("user_id"): (f"{r.get('first_name') or ''} {r.get('last_name') or ''}".strip()
                                or r.get("email") or "Someone")
            for r in roster if r.get("user_id")
        }

        sent = 0
        for t in candidates:
            email = email_by_user.get(t.get("assigned_to"))
            if not email:
                continue

            is_first_reminder = not t.get("last_reminded_at")

            draft = None
            if not t.get("used_ai_assistance"):
                try:
                    from app.services.task_service import TaskService
                    draft = TaskService().request_assistance(t["id"], company_id)
                    if draft:
                        self._tasks.update(t["id"], company_id, {"output": {"note": draft}})
                except Exception as e:
                    log.warning(f"auto-assist draft failed for overdue task {t.get('id')}: {e}")

            days = t.get("days_overdue") or self._task_age_days(t, now)
            try:
                from app.core.email import send_task_overdue_email
                import asyncio
                ok = asyncio.run(send_task_overdue_email(
                    email, t.get("title") or "Task", int(days), draft=draft,
                ))
            except Exception as e:
                log.warning(f"task reminder email failed for task {t.get('id')}: {e}")
                continue
            if ok:
                try:
                    self._tasks.update(t["id"], company_id, {"last_reminded_at": now.isoformat()})
                    sent += 1
                except Exception as e:
                    log.warning(f"could not stamp last_reminded_at for task {t.get('id')}: {e}")

            # Escalate to the owner right away (on the very first reminder) so a
            # workflow never sits silently stuck on one unresponsive teammate —
            # the owner can reassign or take it over themselves from Work.
            if is_first_reminder:
                self._notify_owner_task_stuck(
                    company_id, t, name_by_user.get(t.get("assigned_to"), "Someone"), int(days),
                )
        return sent

    def _notify_owner_task_stuck(
        self, company_id: str, task: dict, assignee_name: str, days_overdue: int,
    ) -> None:
        try:
            company = self._companies.find_one(id=company_id) or {}
            owner_id = company.get("owner_id")
            if not owner_id:
                return
            result = (
                self._companies._db.table("users_profile")
                .select("email").eq("id", owner_id).limit(1).execute()
            )
            owner_email = (result.data or [{}])[0].get("email")
            if not owner_email:
                return
            from app.core.email import send_task_stuck_owner_email
            import asyncio
            asyncio.run(send_task_stuck_owner_email(
                owner_email, task.get("title") or "Task", assignee_name, days_overdue,
            ))
        except Exception as e:
            log.warning(f"owner stuck-task alert failed for task {task.get('id')}: {e}")

    @staticmethod
    def _task_age_days(task: dict, now: datetime) -> int:
        created = task.get("created_at")
        if not created:
            return 0
        try:
            dt = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
            return (now - dt).days
        except Exception:
            return 0

    @staticmethod
    def _cooldown_elapsed(last_reminded_at, now: datetime) -> bool:
        try:
            last_dt = datetime.fromisoformat(str(last_reminded_at).replace("Z", "+00:00"))
            return (now - last_dt) >= timedelta(hours=_REMINDER_COOLDOWN_HOURS)
        except Exception:
            return True
