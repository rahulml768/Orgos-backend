"""
Operational Forecasting — task, workflow, and department level.

Pure data math: query history + capability scores → deterministic outputs.
No LLM involved — numbers come from EMA scores and run timestamps only.

Three forecasters:
  • forecast_task()       — estimate what it takes to complete one task
  • forecast_workflow()   — per-step risk + duration for a workflow template
  • forecast_department() — capacity, throughput, health, bottlenecks
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Optional

from app.repositories.workflow_repository import WorkflowRepository
from app.repositories.capability_repository import CapabilityRepository
from app.repositories.agent_repository import AgentRepository
from app.repositories.approval_repository import ApprovalRepository
from app.services.learning_service import LearningService, _fallback_capability_tag
from app.core.logger import get_logger

log = get_logger(__name__)

# Heuristic minutes for a single agent step with no revision needed.
_BASE_MINUTES = 15
# Expected human approval wait (human is offline most of the time).
_APPROVAL_WAIT_MINUTES = 60
# Multipliers when agent capability score is low.
_RISK_MULTIPLIER = {"low": 1.0, "medium": 1.4, "high": 2.2}


# ── Output data models ─────────────────────────────────────────────────────────

@dataclass
class StepForecast:
    step_id: str
    role: str
    task_preview: str
    estimated_minutes: int
    risk: str                          # "low" | "medium" | "high"
    risk_reason: str
    agent_name: Optional[str] = None
    agent_score: Optional[float] = None


@dataclass
class WorkflowForecast:
    template_slug: str
    steps: list[StepForecast] = field(default_factory=list)
    estimated_total_minutes: int = 0
    historical_avg_minutes: Optional[int] = None
    historical_runs: int = 0
    revision_probability: float = 0.0   # 0–1, fraction of past approvals rejected
    bottleneck_role: Optional[str] = None
    confidence: str = "low"             # "low" | "medium" | "high"


@dataclass
class DepartmentForecast:
    department_id: str
    health_score: float                 # 0–10 composite
    weekly_throughput: float            # completed runs per week (30-day avg)
    avg_completion_minutes: Optional[int]
    success_rate: float                 # completed / total (last 30 days)
    bottleneck_role: Optional[str]      # role with lowest capability score
    weak_capabilities: list[dict]       # [{role, agent_name, capability_tag, score}]
    pending_approvals: int              # backlog in this department
    trend: str                          # "improving" | "stable" | "declining"
    recent_runs: int


@dataclass
class TaskForecast:
    task_text: str
    capability_tag: str
    likely_role: Optional[str]
    agent_name: Optional[str]
    agent_score: Optional[float]
    estimated_minutes: int
    confidence: str                     # "low" | "medium" | "high"
    risk_flags: list[str]
    risk: str                           # "low" | "medium" | "high"


# ── Service ────────────────────────────────────────────────────────────────────

class OpsForecastService:

    def __init__(self) -> None:
        self._wf = WorkflowRepository()
        self._caps = CapabilityRepository()
        self._agents = AgentRepository()
        self._approvals = ApprovalRepository()
        self._learning = LearningService()

    # ── Task Forecasting ──────────────────────────────────────────────────────

    def forecast_task(
        self,
        company_id: str,
        department_id: str,
        task_text: str,
    ) -> TaskForecast:
        """Estimate effort, likely agent, and risk for a single natural-language task."""
        tag = self._learning.classify_capability_tags(
            company_id, [{"text": task_text, "role": ""}],
        )[0]

        # Find the best-performing agent for this capability tag.
        best = self._caps.best_for_tag(company_id, tag, min_samples=1)
        agent_node = self._agents.get_node(best["agent_id"]) if best else None

        # Fallback: find any agent in dept whose role name matches the tag.
        if not agent_node and department_id:
            agent_node = self._agents.find_in_department(
                department_id, tag.replace("_", " ")
            )

        agent_score = float(best["score"]) if best else None
        agent_name = (agent_node or {}).get("name")
        likely_role = (agent_node or {}).get("role")

        # Risk flags.
        risk_flags: list[str] = []
        risk = "low"

        if not agent_node:
            risk = "high"
            risk_flags.append("No agent found for this capability — task may need manual assignment")
        elif agent_score is None:
            risk = "medium"
            risk_flags.append("No performance history yet for this agent/capability")
        elif agent_score < 3.0:
            risk = "high"
            risk_flags.append(
                f"Agent has very low capability score ({agent_score:.1f}/10) — expect revision"
            )
        elif agent_score < 5.0:
            risk = "medium"
            risk_flags.append(f"Capability score below average ({agent_score:.1f}/10)")

        # Check if a repeated-failure escalation has been flagged for this agent.
        if agent_node:
            agent_id = agent_node.get("id")
            if agent_id:
                caps = self._caps.for_agent(agent_id)
                tag_row = next((c for c in caps if c.get("capability_tag") == tag), None)
                if tag_row and float(tag_row.get("score") or 5) < 2.5 and tag_row.get("sample_count", 0) >= 3:
                    risk_flags.append(
                        "ESCALATION: Repeated failures on this capability type — "
                        "review agent before assigning"
                    )
                    risk = "high"

        # Time estimate.
        mult = _RISK_MULTIPLIER[risk]
        est_minutes = max(int(_BASE_MINUTES * mult), _BASE_MINUTES)
        sample_count = (best or {}).get("sample_count", 0)
        confidence = "high" if sample_count >= 5 else ("medium" if sample_count >= 2 else "low")

        return TaskForecast(
            task_text=task_text[:200],
            capability_tag=tag,
            likely_role=likely_role,
            agent_name=agent_name,
            agent_score=agent_score,
            estimated_minutes=est_minutes,
            confidence=confidence,
            risk_flags=risk_flags,
            risk=risk,
        )

    # ── Workflow Forecasting ──────────────────────────────────────────────────

    def forecast_workflow(
        self,
        company_id: str,
        department_id: str,
        template_slug: str,
    ) -> WorkflowForecast:
        """Per-step risk breakdown + total duration estimate for a workflow template."""
        dept_template_id = self._dept_template_id(company_id, department_id)
        template = (
            self._wf.get_template_by_slug(dept_template_id, template_slug)
            if dept_template_id else None
        )

        if not template:
            return WorkflowForecast(template_slug=template_slug, confidence="low")

        steps_def = (template.get("definition") or {}).get("steps") or []

        # Historical completed runs for timing baseline.
        hist = self._completed_runs(company_id, department_id, template_slug, limit=20)
        hist_durations = [r["duration_minutes"] for r in hist if r.get("duration_minutes")]
        historical_avg = int(sum(hist_durations) / len(hist_durations)) if hist_durations else None

        # Rejection rate (from approvals tied to this template slug).
        rejection_rate = self._rejection_rate(company_id, template_slug)

        # Tag every agent step (incl. parallel branches) in ONE batched LLM call —
        # judgment instead of a keyword map, without N calls in the loop below.
        agent_steps: list[dict] = []
        for step in steps_def:
            if step.get("kind", "agent") == "parallel":
                agent_steps.extend(step.get("branches") or [])
            elif step.get("kind", "agent") != "approval":
                agent_steps.append(step)
        step_tags = self._learning.classify_capability_tags(
            company_id,
            [{"text": (s.get("task") or "")[:200], "role": s.get("role") or ""} for s in agent_steps],
        ) if agent_steps else []
        tag_by_step = {id(s): t for s, t in zip(agent_steps, step_tags)}

        step_forecasts: list[StepForecast] = []
        total_minutes = 0
        bottleneck_role: str | None = None
        worst_score: float = 11.0

        for step in steps_def:
            kind = step.get("kind", "agent")
            step_id = step.get("id") or kind

            if kind == "approval":
                sf = StepForecast(
                    step_id=step_id,
                    role="approval",
                    task_preview=step.get("title") or "Human approval",
                    estimated_minutes=_APPROVAL_WAIT_MINUTES,
                    risk="medium",
                    risk_reason="Human-gated — wait time depends on availability",
                )
                step_forecasts.append(sf)
                total_minutes += _APPROVAL_WAIT_MINUTES

            elif kind == "parallel":
                # Parallel branches: concurrently run → add the slowest branch time.
                branches = step.get("branches") or []
                branch_max = 0
                for branch in branches:
                    b_sf = self._one_step_forecast(department_id, branch, tag=tag_by_step.get(id(branch)))
                    step_forecasts.append(b_sf)
                    branch_max = max(branch_max, b_sf.estimated_minutes)
                    score = b_sf.agent_score
                    if score is not None and score < worst_score:
                        worst_score = score
                        bottleneck_role = b_sf.role
                total_minutes += branch_max

            else:
                sf = self._one_step_forecast(department_id, step, tag=tag_by_step.get(id(step)))
                step_forecasts.append(sf)
                total_minutes += sf.estimated_minutes
                score = sf.agent_score
                if score is not None and score < worst_score:
                    worst_score = score
                    bottleneck_role = sf.role

        # Blend estimate with historical if available.
        if historical_avg:
            total_minutes = int(historical_avg * 0.6 + total_minutes * 0.4)

        confidence = "high" if len(hist) >= 5 else ("medium" if len(hist) >= 2 else "low")

        return WorkflowForecast(
            template_slug=template_slug,
            steps=step_forecasts,
            estimated_total_minutes=total_minutes,
            historical_avg_minutes=historical_avg,
            historical_runs=len(hist),
            revision_probability=round(rejection_rate, 2),
            bottleneck_role=bottleneck_role,
            confidence=confidence,
        )

    def _one_step_forecast(self, department_id: str, step: dict,
                           tag: str | None = None) -> StepForecast:
        role = step.get("role") or "unknown"
        task = (step.get("task") or "")[:120]
        step_id = step.get("id") or role

        node = self._agents.find_in_department(department_id, role) if department_id else None
        agent_id = (node or {}).get("id")
        agent_name = (node or {}).get("name")

        # Tag comes pre-classified (batched LLM call in forecast_workflow);
        # role slug is the no-LLM fallback, never a keyword map.
        tag = tag or _fallback_capability_tag(role)
        scores = self._caps.for_agent(agent_id) if agent_id else []
        tag_row = next((s for s in scores if s.get("capability_tag") == tag), None)
        agent_score = float(tag_row["score"]) if tag_row else (
            float(scores[0]["score"]) if scores else None
        )

        if agent_score is None:
            risk, reason = "medium", "No performance data yet"
            est = _BASE_MINUTES
        elif agent_score >= 7.0:
            risk, reason = "low", f"Strong ({agent_score:.1f}/10)"
            est = _BASE_MINUTES
        elif agent_score >= 4.0:
            risk, reason = "medium", f"Average ({agent_score:.1f}/10) — revision possible"
            est = int(_BASE_MINUTES * _RISK_MULTIPLIER["medium"])
        else:
            risk, reason = "high", f"Below threshold ({agent_score:.1f}/10) — revision likely"
            est = int(_BASE_MINUTES * _RISK_MULTIPLIER["high"])

        return StepForecast(
            step_id=step_id,
            role=role,
            task_preview=task,
            estimated_minutes=est,
            risk=risk,
            risk_reason=reason,
            agent_name=agent_name,
            agent_score=agent_score,
        )

    # ── Department Forecasting ────────────────────────────────────────────────

    def forecast_department(
        self,
        company_id: str,
        department_id: str,
    ) -> DepartmentForecast:
        """Capacity, throughput, health score, bottlenecks — from real run history."""
        runs = self._completed_runs(company_id, department_id, template_slug=None, limit=60)
        completed = [r for r in runs if r.get("status") == "completed"]

        weekly_throughput = round(len(completed) / 4.0, 1)  # 30-day / 4 weeks
        success_rate = round(len(completed) / max(len(runs), 1), 2)

        durations = [r["duration_minutes"] for r in completed if r.get("duration_minutes")]
        avg_completion = int(sum(durations) / len(durations)) if durations else None

        trend = self._dept_trend(runs)

        # Scan all agents for weak capability spots.
        agents = self._agents.get_by_department(department_id)
        weak_caps: list[dict] = []
        all_scores: list[float] = []
        bottleneck_role: str | None = None
        worst_score: float = 11.0

        for a in agents:
            agent_id = a.get("id")
            role = a.get("role") or "unknown"
            if not agent_id or "director" in role.lower():
                continue
            scores = self._caps.for_agent(agent_id)
            for s in scores:
                v = float(s.get("score") or 5.0)
                n = int(s.get("sample_count") or 0)
                all_scores.append(v)
                if v < 4.0 and n >= 2:
                    weak_caps.append({
                        "role": role,
                        "agent_name": a.get("name"),
                        "capability_tag": s.get("capability_tag"),
                        "score": round(v, 1),
                        "sample_count": n,
                    })
                if v < worst_score and n >= 2:
                    worst_score = v
                    bottleneck_role = role

        avg_cap = sum(all_scores) / len(all_scores) if all_scores else 5.0
        # Health = 50% success rate component + 50% capability component
        health = round((success_rate * 5.0) + (min(avg_cap, 10.0) * 0.5), 1)
        health = min(10.0, max(0.0, health))

        # Count pending approvals in this dept.
        try:
            all_pending = self._approvals.get_by_company(company_id, status="pending")
            pending_count = sum(
                1 for ap in all_pending
                if ap.get("department_id") == department_id
            )
        except Exception:
            pending_count = 0

        return DepartmentForecast(
            department_id=department_id,
            health_score=health,
            weekly_throughput=weekly_throughput,
            avg_completion_minutes=avg_completion,
            success_rate=success_rate,
            bottleneck_role=bottleneck_role,
            weak_capabilities=sorted(weak_caps, key=lambda x: x["score"])[:5],
            pending_approvals=pending_count,
            trend=trend,
            recent_runs=len(runs),
        )

    # ── Internals ─────────────────────────────────────────────────────────────

    def _completed_runs(
        self,
        company_id: str,
        department_id: str | None,
        template_slug: str | None,
        limit: int = 30,
    ) -> list[dict]:
        """Fetch finished runs and attach duration_minutes computed from timestamps."""
        try:
            from app.db.client import supabase
            q = (
                supabase.table("workflow_runs")
                .select("id, status, template_slug, created_at, updated_at, department_id")
                .eq("company_id", company_id)
                .in_("status", ["completed", "failed"])
                .order("created_at", desc=True)
                .limit(limit)
            )
            if department_id:
                q = q.eq("department_id", department_id)
            if template_slug:
                q = q.eq("template_slug", template_slug)
            rows = q.execute().data or []
        except Exception as e:
            log.warning(f"_completed_runs query failed: {e}")
            return []

        result: list[dict] = []
        for r in rows:
            minutes: int | None = None
            try:
                t0 = datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
                t1 = datetime.fromisoformat(r["updated_at"].replace("Z", "+00:00"))
                diff = int((t1 - t0).total_seconds() / 60)
                if diff > 0:
                    minutes = diff
            except Exception:
                pass
            result.append({**r, "duration_minutes": minutes})
        return result

    def _rejection_rate(self, company_id: str, template_slug: str) -> float:
        """Fraction of approvals tied to this template slug that were rejected."""
        try:
            from app.db.client import supabase
            rows = (
                supabase.table("approvals")
                .select("status, payload")
                .eq("company_id", company_id)
                .in_("status", ["approved", "rejected"])
                .order("created_at", desc=True)
                .limit(60)
                .execute()
                .data or []
            )
            linked = [
                r for r in rows
                if (r.get("payload") or {}).get("workflow_slug") == template_slug
            ]
            if not linked:
                return 0.0
            return sum(1 for r in linked if r["status"] == "rejected") / len(linked)
        except Exception as e:
            log.warning(f"_rejection_rate failed: {e}")
            return 0.0

    def _dept_trend(self, runs: list[dict]) -> str:
        """Compare success rate last 2 weeks vs prior 2 weeks."""
        if len(runs) < 4:
            return "stable"
        now = datetime.now(timezone.utc)
        cut2 = now - timedelta(weeks=2)
        cut4 = now - timedelta(weeks=4)

        recent: list[dict] = []
        prior: list[dict] = []
        for r in runs:
            try:
                ts = datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
            except Exception:
                continue
            if ts >= cut2:
                recent.append(r)
            elif ts >= cut4:
                prior.append(r)

        def rate(batch: list[dict]) -> float:
            return (
                sum(1 for r in batch if r.get("status") == "completed") / len(batch)
                if batch else 0.5
            )

        r_rate, p_rate = rate(recent), rate(prior)
        if r_rate > p_rate + 0.10:
            return "improving"
        if r_rate < p_rate - 0.10:
            return "declining"
        return "stable"

    def _dept_template_id(self, company_id: str, department_id: str) -> str | None:
        """Resolve department_templates.id for this dept (needed to load workflow templates)."""
        try:
            from app.db.client import supabase
            dept_row = (
                supabase.table("departments")
                .select("name")
                .eq("id", department_id)
                .limit(1)
                .execute()
                .data
            )
            if not dept_row:
                return None
            dept_name = (dept_row[0].get("name") or "").split()[0]
            res = (
                supabase.table("department_templates")
                .select("id")
                .ilike("name", f"{dept_name}%")
                .limit(1)
                .execute()
                .data
            )
            return res[0]["id"] if res else None
        except Exception as e:
            log.warning(f"_dept_template_id failed: {e}")
            return None
