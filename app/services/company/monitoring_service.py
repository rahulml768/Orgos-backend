"""
Background monitoring - runs on the 30-min heartbeat.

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
from app.repositories.memory_repository import MemoryRepository
from app.repositories.task_repository import TaskRepository
from app.repositories.department_authority_repository import DepartmentAuthorityRepository
from app.services.company.guardrail_service import GuardrailService
from app.core.logger import get_logger

log = get_logger(__name__)

# Don't re-email the same person about the same task more than once a day.
_REMINDER_COOLDOWN_HOURS = 24
# No due_date set, but sitting untouched this long → treat as needing a nudge too.
_STALE_TASK_DAYS = 3
#: Memory type holding "the stale-approval nag already went out on this day" - the same
#: per-day marker idiom the proactive pass uses, for the same reason: the heartbeat wakes
#: every 30 minutes and an approval stays stale until somebody answers it.
_STALE_ALERT_MARKER = "stale_approval_alert"


def _moment(value) -> datetime:
    """A stored time as an aware datetime; the distant past when unreadable."""
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


class MonitoringService:

    def __init__(self) -> None:
        self._companies = CompanyRepository()
        self._workflows = WorkflowRepository()
        self._approvals = ApprovalRepository()
        self._briefings = BriefingRepository()
        self._memory = MemoryRepository()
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
        tasks_covered = self._cover_stalled_human_tasks(company_id, g)
        return {
            "runtime_stopped": runtime_stopped,
            "stale_alerts": stale_alerts,
            "task_reminders": task_reminders,
            "tasks_covered": tasks_covered,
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
                from app.services.company.audit_service import AuditService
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

        # An approval stays stale until a person answers it, so "is it stale" is true on
        # every one of the day's ~48 ticks. Without this the nag was written 48 times a
        # day, which did far worse than spam: see _alert_sent_today.
        if self._alert_sent_today(company_id):
            return 0
        # Each approval is named once, when it goes stale; the morning briefing lists every
        # waiting one with its age. Sent every night, the same five were said twice a day,
        # cut at 40 characters ("Approve all: Marketing - week of 23 Nov ").
        last = self._briefings.last_sent_at(company_id, "stale_approval")
        told_before = (last - timedelta(hours=float(hours))) if last else None
        fresh = [a for a in stale if not told_before or _moment(a.get("created_at")) >= told_before]
        if not fresh:
            return 0
        titles = "; ".join(str(a.get("title") or "Approval").strip() for a in fresh[:5])
        extra = f" (+{len(fresh) - 5} more)" if len(fresh) > 5 else ""
        others = len(stale) - len(fresh)
        content = (
            f"⏳ {len(fresh)} approval(s) now waiting over {hours}h: {titles}{extra}. "
            + (f"{others} more {'is' if others == 1 else 'are'} waiting from before, in your morning briefing. "
               if others else "")
            + "Review in Approvals when ready - workflows stay paused until you decide."
        )
        try:
            # `kind` is what stops this from impersonating the morning briefing. Everything
            # Alex writes unprompted shares this one table, and save() leaves `kind` to the
            # column default ('daily') unless it is told otherwise - so a nag written with
            # no kind was indistinguishable from a real check-in, and BriefingService's
            # exists_today() read it as "already briefed" and skipped the founder's
            # briefing for the rest of the day, every day, silently.
            self._briefings.save(company_id, owner, content, approvals_count=len(stale),
                                 tasks_count=0, kind="stale_approval")
            self._mark_alert_sent(company_id)
            from app.services.company.audit_service import AuditService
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

    def _alert_sent_today(self, company_id: str) -> bool:
        """Has today's stale-approval nag already gone out?

        Keyed on the COMPANY's day, not the server's - the same rule company_clock exists
        for. Keyed on UTC, a nag written at 23:00 in Asia/Kolkata would mark itself against
        tomorrow and fire again a few hours later.

        Fails open (False) on a lookup error: a nag sent twice is noise, a nag never sent is
        an approval queue nobody is told about.
        """
        try:
            rows = self._memory.get_by_type(company_id, _STALE_ALERT_MARKER, limit=1)
            return bool(rows) and (rows[0].get("content") or "").strip() == self._today(company_id)
        except Exception:
            return False

    def _mark_alert_sent(self, company_id: str) -> None:
        try:
            self._memory.save(company_id, _STALE_ALERT_MARKER, title=None,
                              content=self._today(company_id), source="monitoring")
        except Exception as e:
            log.debug(f"stale approval marker skipped: {e}")

    @staticmethod
    def _today(company_id: str) -> str:
        from app.services.company.company_clock import local_date

        return local_date(company_id)

    def _cover_stalled_human_tasks(self, company_id: str, guardrails: dict) -> int:
        """Let an AI teammate finish a human's workflow task once it is far enough
        past due, so one person's absence doesn't hold a whole run.

        Deliberately makes no attempt to work out WHY it stalled - leave, illness, a
        forgotten task or someone quietly ignoring it all look identical from here,
        and guessing would only produce a wrong accusation. The trigger is simply that
        the work is late and the run is blocked.

        The AI's answer is not published on the person's behalf: completing with
        `used_ai_assistance` routes it into the existing review gate first, so a human
        still signs off before it counts. The assignee is told, not bypassed silently.
        """
        hours = guardrails.get("cover_human_task_after_hours")
        if hours is None:
            return 0
        try:
            hours = float(hours)
        except (TypeError, ValueError):
            return 0

        try:
            tasks = self._tasks.get_open_workflow_tasks(company_id)
        except Exception:
            return 0

        now = datetime.now(timezone.utc)
        covered = 0
        for t in tasks:
            if not t.get("workflow_run_id") or t.get("status") not in ("pending", "in_progress"):
                continue
            if t.get("used_ai_assistance"):
                continue          # already went down the assisted path

            overdue_hours = self._hours_past_due(t, now)
            if overdue_hours is None or overdue_hours < hours:
                continue

            # Reuse the draft the reminder pass already produced where there is one;
            # only ask an agent to write from scratch when there isn't.
            from app.services.workflow.task_service import TaskService
            draft = ((t.get("output") or {}) or {}).get("note") if isinstance(t.get("output"), dict) else None
            if not draft:
                try:
                    draft = TaskService().request_assistance(t["id"], company_id, unattended=True)
                except Exception as e:
                    log.warning(f"cover draft failed for task {t.get('id')}: {e}")
                    continue
            if not draft:
                continue

            try:
                TaskService().update_task(t["id"], company_id, {
                    "status": "completed",
                    "output": {"note": draft, "covered_by_ai": True},
                    "used_ai_assistance": True,
                })
                covered += 1
                log.info(
                    f"[monitoring] AI covered stalled task '{t.get('title')}' "
                    f"({overdue_hours:.0f}h past due) - queued for review"
                )
                self._notify_task_covered(company_id, t, overdue_hours)
            except Exception as e:
                log.warning(f"could not cover task {t.get('id')}: {e}")
        return covered

    def _notify_task_covered(self, company_id: str, task: dict, overdue_hours: float) -> None:
        """Tell the assignee it was covered - being quietly replaced is worse than
        being late, and they may have been mid-way through it."""
        try:
            roster = self._authorities.list_for_company(company_id)
            email = next((r.get("email") for r in roster
                          if r.get("user_id") == task.get("assigned_to")), None)
            if not email:
                return
            from app.core.email import send_digest_email
            import asyncio
            asyncio.run(send_digest_email(
                email,
                f"Covered for you: {task.get('title') or 'your task'}",
                f"'{task.get('title')}' was {overdue_hours:.0f} hours past due and a workflow "
                "was waiting on it, so an AI teammate drafted it to keep the run moving. "
                "It is queued for review, not published - if you were already working on "
                "this, reply on the task and your version replaces the draft.",
                company_id=company_id,
            ))
        except Exception as e:
            log.debug(f"cover notice skipped for task {task.get('id')}: {e}")

    @staticmethod
    def _hours_past_due(task: dict, now: datetime) -> float | None:
        """Hours past the deadline, or past creation when no deadline was set."""
        stamp = task.get("due_date") or task.get("created_at")
        if not stamp:
            return None
        try:
            when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return (now - when).total_seconds() / 3600.0

    def _remind_overdue_human_tasks(self, company_id: str) -> int:
        """Email the assignee of any overdue or stale task - throttled so the same person
        isn't emailed more than once a day.

        Deliberately NOT limited to workflow tasks any more. That filter came from where
        reminders were first built, not from a reason a standalone task deserves less
        chasing - and it meant a task Alex created during his own morning review could sit
        a month past due while nobody was ever told. The proactive pass creates precisely
        those tasks, so the product was manufacturing work that no one would ever be
        nudged about.

        Auto-COVER (below) stays workflow-only on purpose: reminding someone is
        reversible, an AI silently finishing their task is a bigger step and belongs to a
        blocked run, not to every loose to-do.
        """
        try:
            tasks = self._tasks.get_open_assigned_tasks(company_id)
        except Exception:
            return 0

        now = datetime.now(timezone.utc)
        candidates = []
        for t in tasks:
            if t.get("status") not in ("pending", "in_progress"):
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
                    from app.services.workflow.task_service import TaskService
                    # Unattended here too: they are already past due and not replying,
                    # so a finished draft they can edit beats a list of questions -
                    # and the cover pass may later submit this very draft.
                    draft = TaskService().request_assistance(t["id"], company_id, unattended=True)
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
            # workflow never sits silently stuck on one unresponsive teammate -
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
            from app.services.social.digest_delivery import chosen_updates_email
            owner_email = chosen_updates_email(company)          # the updates address when one is set
            if not owner_email:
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
