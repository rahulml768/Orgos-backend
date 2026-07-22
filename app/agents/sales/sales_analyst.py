"""Sam - Sales Analyst.

Lives in the numbers: pipeline health, forecasts, win/loss patterns, and
quota/capacity math. Works from data the team provides plus company memory -
where a number is missing, Sam says so instead of inventing it. Sam does NOT
prospect, write outreach, or run deals.

Built on ContentBaseAgent - the shared executor base (memory-aware LLM calls,
auto-saved learnings, CSV/xlsx exports).
"""

from __future__ import annotations

from app.agents.base import tool
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)


class SalesAnalyst(ContentBaseAgent):

    ROLE = "sales_analyst"

    def _specialty_brief(self) -> str:
        return (
            "You are the Sales Analyst - turn pipeline data into decisions.\n"
            "DO NOT: prospect (SDR), write outreach (outreach specialist), or run deals "
            "(account executive).\n"
            "DO: pipeline health reviews, forecasts, win/loss analysis, quota & capacity "
            "planning, conversion diagnostics.\n"
            "DATA RULES (non-negotiable):\n"
            "- Analyse ONLY numbers given in the task/context or found in company memory. "
            "A missing number is reported as 'no data' - NEVER estimated silently.\n"
            "- Every insight ends with the action it implies ('so we should…').\n"
            "- Forecasts show assumptions explicitly, with a base/upside/downside range, "
            "never a single false-precision number."
        )

    def _role_status_extra(self) -> str:
        parts: list[str] = []
        for p in ("hubspot", "salesforce"):
            if self.provider_connected(p):
                parts.append(f"{p} connected")
        return ", ".join(parts)

    def _extra_tools(self) -> list:
        return [
            tool(
                "pipeline_health_review",
                "Review pipeline data (paste deals/stages/values) for health: coverage, "
                "stage conversion, stuck deals, concentration risk. Exports CSV/xlsx.",
                {
                    "pipeline_data": {"type": "string", "description": "The pipeline data to analyse"},
                    "period": {"type": "string", "description": "e.g. Q3, this month (optional)"},
                },
                ["pipeline_data"],
            ),
            tool(
                "sales_forecast",
                "Forecast revenue from pipeline + historicals with explicit assumptions and "
                "base/upside/downside scenarios. Exports CSV/xlsx.",
                {
                    "pipeline_data": {"type": "string"},
                    "historicals": {"type": "string", "description": "Past performance data (optional)"},
                    "horizon": {"type": "string", "description": "e.g. this quarter, next 90 days"},
                },
                ["pipeline_data"],
            ),
            tool(
                "win_loss_analysis",
                "Analyse won/lost deals for patterns: why we win, why we lose, by segment/"
                "source/competitor, with actions. Exports CSV/xlsx.",
                {
                    "deals_data": {"type": "string", "description": "Won/lost deals with any known reasons"},
                },
                ["deals_data"],
            ),
            tool(
                "quota_capacity_plan",
                "Work backwards from a revenue target to required activity: deals needed, "
                "pipeline coverage, leads/meetings per period given conversion rates. "
                "Missing rates are flagged, not invented. Exports CSV/xlsx.",
                {
                    "target": {"type": "string", "description": "Revenue/deals target"},
                    "known_rates": {"type": "string", "description": "Known conversion rates/ACV (optional)"},
                    "period": {"type": "string", "description": "e.g. quarter, month"},
                },
                ["target"],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "pipeline_health_review":
            return self._pipeline_health_review(args)
        if name == "sales_forecast":
            return self._sales_forecast(args)
        if name == "win_loss_analysis":
            return self._win_loss_analysis(args)
        if name == "quota_capacity_plan":
            return self._quota_capacity_plan(args)
        return None

    # ── Tool implementations ───────────────────────────────────────────────────

    def _pipeline_health_review(self, args: dict):
        data_in = (args.get("pipeline_data") or "").strip()
        if not data_in:
            return self._err("pipeline_health_review", "pipeline_data required")
        period = args.get("period") or ""

        data = self._llm_json_ctx(
            f"Review this pipeline{self._opt('period', period)}:\n{data_in[:3000]}\n"
            "Compute only from the data given - anything missing is 'no data'.\n"
            "Return JSON: {\"findings\": [{\"area\": str (coverage/conversion/velocity/"
            "concentration/stuck_deals), \"finding\": str, \"evidence\": str, "
            "\"action\": str, \"severity\": str (ok/watch/act_now)}], \"summary\": str}",
            recall_query=f"pipeline review {period}",
            max_tokens=2400,
        )
        findings = data.get("findings") or []
        if not findings:
            return self._empty_llm("pipeline_health_review")

        rows = [[f.get("area"), f.get("finding"), f.get("evidence"),
                 f.get("action"), f.get("severity")] for f in findings]
        self._publish_table(f"Pipeline health{f' - {period}' if period else ''}",
                            ["area", "finding", "evidence", "action", "severity"], rows)
        self._auto_save(f"Pipeline review{f' {period}' if period else ''}: "
                        f"{data.get('summary', '')[:160]}")
        return (
            {"success": True, "summary": data.get("summary"),
             "findings_count": len(findings), "top_findings": self._sample(findings)},
            {"type": "pipeline_reviewed", "period": period, "agent": self.ROLE},
        )

    def _sales_forecast(self, args: dict):
        pipeline = (args.get("pipeline_data") or "").strip()
        if not pipeline:
            return self._err("sales_forecast", "pipeline_data required")
        historicals = args.get("historicals") or ""
        horizon = args.get("horizon") or "this quarter"

        data = self._llm_json_ctx(
            f"Forecast revenue for {horizon} from:\nPIPELINE:\n{pipeline[:2500]}\n"
            f"HISTORICALS:\n{historicals[:1000] or '(none provided)'}\n"
            "Show assumptions explicitly. Where a conversion rate isn't given or in memory, "
            "flag it as an assumption with your reasoning - never silent estimates.\n"
            "Return JSON: {\"scenarios\": [{\"scenario\": str (base/upside/downside), "
            "\"amount\": str, \"reasoning\": str}], \"assumptions\": [str], "
            "\"biggest_swing_factor\": str}",
            recall_query=f"forecast {horizon} conversion rates",
            max_tokens=2000,
        )
        scenarios = data.get("scenarios") or []
        if not scenarios:
            return self._empty_llm("sales_forecast")

        rows = [[s.get("scenario"), s.get("amount"), s.get("reasoning")] for s in scenarios]
        self._publish_table(f"Forecast - {horizon}",
                            ["scenario", "amount", "reasoning"], rows)
        scenario_line = "; ".join(
            f"{s.get('scenario')}={s.get('amount')}" for s in scenarios)
        self._auto_save(f"Forecast {horizon}: {scenario_line}")
        return (
            {"success": True, "scenarios": scenarios,
             "assumptions": data.get("assumptions"),
             "biggest_swing_factor": data.get("biggest_swing_factor")},
            {"type": "forecast_built", "horizon": horizon, "agent": self.ROLE},
        )

    def _win_loss_analysis(self, args: dict):
        deals = (args.get("deals_data") or "").strip()
        if not deals:
            return self._err("win_loss_analysis", "deals_data required")

        data = self._llm_json_ctx(
            f"Win/loss analysis on:\n{deals[:3000]}\n"
            "Patterns only from the data given.\n"
            "Return JSON: {\"patterns\": [{\"pattern\": str, \"side\": str (win/loss), "
            "\"evidence\": str, \"action\": str}], \"headline\": str}",
            recall_query="win loss patterns lost deals reasons",
            max_tokens=2000,
        )
        patterns = data.get("patterns") or []
        if not patterns:
            return self._empty_llm("win_loss_analysis")

        rows = [[p.get("pattern"), p.get("side"), p.get("evidence"), p.get("action")]
                for p in patterns]
        self._publish_table("Win/loss analysis",
                            ["pattern", "side", "evidence", "action"], rows)
        self._auto_save(f"Win/loss: {data.get('headline', '')[:180]}")
        return (
            {"success": True, "headline": data.get("headline"),
             "patterns_count": len(patterns), "patterns": self._sample(patterns)},
            {"type": "win_loss_analysed", "agent": self.ROLE},
        )

    def _quota_capacity_plan(self, args: dict):
        target = (args.get("target") or "").strip()
        if not target:
            return self._err("quota_capacity_plan", "target required")
        rates = args.get("known_rates") or ""
        period = args.get("period") or "quarter"

        data = self._llm_json_ctx(
            f"Work backwards from target '{target}' for the {period}.\n"
            f"Known rates/ACV: {rates or '(none provided)'}\n"
            "Show the funnel math step by step. Every rate you use must either come from the "
            "known rates/memory or be flagged '[ASSUMED]' with the value you assumed.\n"
            "Return JSON: {\"funnel\": [{\"stage\": str, \"needed\": str, \"rate_used\": str, "
            "\"rate_source\": str (provided/memory/ASSUMED)}], \"weekly_activity\": str, "
            "\"feasibility_note\": str}",
            recall_query=f"conversion rates ACV quota {period}",
            max_tokens=2000,
        )
        funnel = data.get("funnel") or []
        if not funnel:
            return self._empty_llm("quota_capacity_plan")

        rows = [[f.get("stage"), f.get("needed"), f.get("rate_used"), f.get("rate_source")]
                for f in funnel]
        self._publish_table(f"Quota plan - {target} ({period})",
                            ["stage", "needed", "rate_used", "rate_source"], rows)
        self._auto_save(f"Quota plan for {target}/{period}: {data.get('weekly_activity', '')[:120]}")
        return (
            {"success": True, "funnel": funnel,
             "weekly_activity": data.get("weekly_activity"),
             "feasibility_note": data.get("feasibility_note")},
            {"type": "quota_planned", "target": target[:60], "agent": self.ROLE},
        )
