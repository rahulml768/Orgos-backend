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
from app.services.guardrail_service import GuardrailService
from app.core.logger import get_logger

log = get_logger(__name__)


class MonitoringService:

    def __init__(self) -> None:
        self._companies = CompanyRepository()
        self._workflows = WorkflowRepository()
        self._approvals = ApprovalRepository()
        self._briefings = BriefingRepository()
        self._guardrails = GuardrailService()

    def monitor_all_companies(self) -> dict:
        totals = {"runtime_stopped": 0, "stale_alerts": 0}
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
            except Exception as e:
                log.warning(f"monitoring failed for {cid}: {e}")
        return totals

    def monitor_company(self, company_id: str, guardrails: dict | None = None) -> dict:
        g = guardrails or self._guardrails.get_guardrails(company_id)
        runtime_stopped = self._stop_overtime_workflows(company_id, g)
        stale_alerts = self._alert_stale_approvals(company_id, g)
        return {"runtime_stopped": runtime_stopped, "stale_alerts": stale_alerts}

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
