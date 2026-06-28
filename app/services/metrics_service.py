"""
Metrics Service — agent usage summaries, budget status, and budget alerts.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from app.repositories.metrics_repository import MetricsRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class MetricsService:

    def __init__(self) -> None:
        self._repo = MetricsRepository()

    # ── Usage ─────────────────────────────────────────────────────────────────

    def get_agent_usage(
        self,
        company_id: str,
        date_from: str,
        date_to: str,
        *,
        agent_id: str | None = None,
        department_id: str | None = None,
    ) -> dict:
        """Per-agent breakdown for a date range, with aggregated totals."""
        rows = self._repo.get_daily_usage(
            company_id, date_from, date_to,
            agent_id=agent_id, department_id=department_id,
        )

        # Aggregate per agent across all days / models in range.
        by_agent: dict[str, dict] = {}
        for r in rows:
            key = r.get("agent_id") or "system"
            if key not in by_agent:
                by_agent[key] = {
                    "agent_id":         r.get("agent_id"),
                    "agent_name":       r.get("agent_name"),
                    "agent_role":       r.get("agent_role"),
                    "department_id":    r.get("department_id"),
                    "llm_calls":        0,
                    "prompt_tokens":    0,
                    "completion_tokens": 0,
                    "total_tokens":     0,
                    "cost_usd":         0.0,
                    "tasks_started":    0,
                    "tasks_completed":  0,
                    "tasks_rejected":   0,
                }
            a = by_agent[key]
            a["llm_calls"]         += r.get("llm_calls") or 0
            a["prompt_tokens"]     += r.get("prompt_tokens") or 0
            a["completion_tokens"] += r.get("completion_tokens") or 0
            a["total_tokens"]      += r.get("total_tokens") or 0
            a["cost_usd"]          += float(r.get("cost_usd") or 0)
            a["tasks_started"]     += r.get("tasks_started") or 0
            a["tasks_completed"]   += r.get("tasks_completed") or 0
            a["tasks_rejected"]    += r.get("tasks_rejected") or 0

        agents = sorted(by_agent.values(), key=lambda x: -x["total_tokens"])
        for a in agents:
            a["cost_usd"] = round(a["cost_usd"], 4)

        totals = {
            "llm_calls":        sum(a["llm_calls"] for a in agents),
            "total_tokens":     sum(a["total_tokens"] for a in agents),
            "cost_usd":         round(sum(a["cost_usd"] for a in agents), 4),
            "tasks_completed":  sum(a["tasks_completed"] for a in agents),
            "tasks_rejected":   sum(a["tasks_rejected"] for a in agents),
        }

        return {
            "date_from": date_from,
            "date_to":   date_to,
            "agents":    agents,
            "totals":    totals,
            "daily_rows": rows,
        }

    def get_budget_status(self, company_id: str) -> dict:
        """Current month usage vs budget — includes % used and alert flag."""
        now = datetime.now(timezone.utc)
        monthly = self._repo.get_monthly_totals(company_id, now.year, now.month)
        budget = self._repo.get_budget(company_id)

        token_limit = (budget or {}).get("monthly_token_limit")
        cost_limit  = (budget or {}).get("monthly_cost_limit_usd")
        threshold   = int((budget or {}).get("alert_threshold_pct") or 80)

        used_tokens = monthly.get("total_tokens", 0)
        used_cost   = float(monthly.get("total_cost_usd") or 0)

        token_pct = round(used_tokens / token_limit * 100, 1) if token_limit else None
        cost_pct  = round(used_cost / float(cost_limit) * 100, 1) if cost_limit else None

        alerts: list[str] = []
        if token_pct is not None and token_pct >= threshold:
            alerts.append(
                f"Token budget alert: {token_pct:.0f}% used "
                f"({used_tokens:,} / {token_limit:,} tokens)"
            )
        if cost_pct is not None and cost_pct >= threshold:
            alerts.append(
                f"Cost budget alert: {cost_pct:.0f}% used "
                f"(${used_cost:.2f} / ${cost_limit:.2f})"
            )

        return {
            "year":             now.year,
            "month":            now.month,
            "used_tokens":      used_tokens,
            "used_cost_usd":    used_cost,
            "token_limit":      token_limit,
            "cost_limit_usd":   cost_limit,
            "token_pct_used":   token_pct,
            "cost_pct_used":    cost_pct,
            "alert_threshold":  threshold,
            "alerts":           alerts,
            "over_budget":      bool(
                (token_pct is not None and token_pct >= 100)
                or (cost_pct is not None and cost_pct >= 100)
            ),
            "llm_calls":        monthly.get("total_llm_calls", 0),
            "tasks_completed":  monthly.get("tasks_completed", 0),
            "tasks_rejected":   monthly.get("tasks_rejected", 0),
        }

    def set_budget(
        self,
        company_id: str,
        *,
        monthly_token_limit: int | None,
        monthly_cost_limit_usd: float | None,
        alert_threshold_pct: int = 80,
    ) -> dict | None:
        return self._repo.upsert_budget(
            company_id,
            monthly_token_limit=monthly_token_limit,
            monthly_cost_limit_usd=monthly_cost_limit_usd,
            alert_threshold_pct=alert_threshold_pct,
        )
