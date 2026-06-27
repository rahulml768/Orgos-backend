"""
Campaign Manager (Parker) — owns campaign execution end-to-end.

Sits between strategy (Director) and channel execution (its ad managers). It
plans campaigns, allocates budget, builds calendars, sets trackable KPIs (wired
into the company OKR system), launches (human-approved), and — once ad platforms
are connected — monitors and optimises. It orchestrates its channel managers
(Meta / Google ads) via delegation.

Design notes:
  - Reuses existing services (deliverables → Excel/CSV, OKRs, approvals,
    integration checks) rather than re-implementing them.
  - Heavy lifting (structured extraction) goes through the shared, token-bounded
    `llm_json` helper on the base agent.
  - Integration-gated tools degrade gracefully: if the ad platform isn't
    connected they tell the user what to connect instead of failing.
"""

from __future__ import annotations

from app.agents.base import EmployeeAgent, tool
from app.services.research_deliverable_service import ResearchDeliverableService
from app.repositories.okr_repository import OkrRepository
from app.repositories.campaign_repository import CampaignRepository
from app.services.ads_platform_service import AdsPlatformService
from app.services.campaign_guardian import evaluate_guardrails
from app.core.logger import get_logger

log = get_logger(__name__)

# Ad platforms this manager can launch on / monitor once connected via Pipedream.
AD_PROVIDERS = ("meta_ads", "google_ads", "linkedin_ads", "tiktok_ads")


class CampaignManager(EmployeeAgent):
    ROLE = "campaign_manager"

    def __init__(self, company_id: str, node: dict, *, depth: int = 0):
        super().__init__(company_id, node, depth=depth)
        self._files = ResearchDeliverableService()
        self._okrs = OkrRepository()
        self._campaigns = CampaignRepository()
        self._ads = AdsPlatformService()
        self._artifacts: list[dict] = []

    # ── Role framing ──────────────────────────────────────────────────────────

    def _role_brief(self) -> str:
        return (
            "AS CAMPAIGN MANAGER you OWN execution — you turn a goal into a running, measured "
            "campaign. Operate, don't theorise:\n"
            "1) plan_campaign → a concrete brief (audience, channel mix, message, KPIs, timeline).\n"
            "2) allocate_budget across channels with projected CAC/ROAS; build_calendar for timing.\n"
            "3) set_campaign_kpis so success is trackable (these become company OKRs).\n"
            "4) Delegate channel execution to Kai (meta_ads_manager) and Logan (google_ads_manager) "
            "via delegate_to — narrow subtasks only (structure, keywords, creatives, platform insights). "
            "For LinkedIn Ads and TikTok Ads, use launch_campaign with platform linkedin_ads or tiktok_ads "
            "when those integrations are connected. "
            "Delegate email program execution to Elliot (email_marketing_manager) — segments, flows, "
            "cadence, sends — not copy writing (Blake). For organic social publishing, delegate to Quinn "
            "(social_media_manager). For key-account context, pull Avery (account_manager).\n"
            "5) launch_campaign for any paid spend — it ALWAYS goes through human approval; never "
            "claim a campaign is live before approval.\n"
            "6) Once live, check_performance and optimise (reallocate / pause / scale).\n"
            "RULES: never invent performance numbers; reuse past learnings (recall); save durable "
            "decisions (save_learning)."
        )

    # ── Tools ─────────────────────────────────────────────────────────────────

    def _extra_tools(self) -> list:
        return [
            tool("plan_campaign",
                 "Produce a structured campaign brief: objective, audience, channel mix, core "
                 "message, KPIs and timeline. Use before budgeting or launching.",
                 {"objective": {"type": "string"}, "audience": {"type": "string"},
                  "channels": {"type": "array", "items": {"type": "string"}},
                  "budget": {"type": "string", "description": "Budget amount as text"}, "timeline": {"type": "string"}},
                 ["objective"]),
            tool("allocate_budget",
                 "Split a total budget across channels with rationale + projected CAC/ROAS/leads. "
                 "Publishes a budget table (Excel + CSV).",
                 {"total_budget": {"type": "string", "description": "Total budget amount as text"},
                  "channels": {"type": "array", "items": {"type": "string"}},
                  "objective": {"type": "string"}},
                 ["total_budget"]),
            tool("build_calendar",
                 "Build a week-by-week campaign calendar (channel, activity, asset, owner). "
                 "Publishes a calendar table (Excel + CSV).",
                 {"campaign": {"type": "string"}, "weeks": {"type": "integer"},
                  "channels": {"type": "array", "items": {"type": "string"}}},
                 ["campaign"]),
            tool("set_campaign_kpis",
                 "Set measurable KPI targets for a campaign — these are saved as a trackable "
                 "company objective (OKR) with key results.",
                 {"campaign": {"type": "string"}, "timeframe": {"type": "string"},
                  "kpis": {"type": "array", "items": {"type": "object", "properties": {
                      "metric": {"type": "string"}, "target": {"type": "number"},
                      "current": {"type": "number"}, "unit": {"type": "string"}}}}},
                 ["campaign", "kpis"]),
            tool("launch_campaign",
                 "Launch a PAID campaign on a channel. Spends money → ALWAYS routed through human "
                 "approval; does NOT go live directly. ALWAYS set guardrails (safety limits) so the "
                 "Guardian can auto-pause it if it bleeds cash. platform: meta_ads|google_ads|linkedin_ads|tiktok_ads.",
                 {"platform": {"type": "string"}, "objective": {"type": "string"},
                  "budget": {"type": "string", "description": "Budget amount as text"}, "audience": {"type": "string"},
                  "creative_angle": {"type": "string"},
                  "guardrails": {"type": "object", "description": "Safety limits",
                                 "properties": {
                                     "max_daily_spend": {"type": "number"},
                                     "max_cpa": {"type": "number"},
                                     "min_roas": {"type": "number"},
                                     "max_spend_no_conv": {"type": "number"}}}},
                 ["platform", "objective", "budget"]),
            tool("set_guardrails",
                 "Set/adjust safety limits on an active campaign so the Guardian auto-pauses it when "
                 "it bleeds cash (e.g. blown daily spend, CPA too high, ROAS too low, spend with no "
                 "conversions). campaign = the campaign name.",
                 {"campaign": {"type": "string"}, "max_daily_spend": {"type": "number"},
                  "max_cpa": {"type": "number"}, "min_roas": {"type": "number"},
                  "max_spend_no_conv": {"type": "number"}},
                 ["campaign"]),
            tool("pause_campaign",
                 "Manually pause an active campaign (stops spend). Protective, so it runs directly.",
                 {"campaign": {"type": "string"}, "reason": {"type": "string"}},
                 ["campaign"]),
            tool("check_performance",
                 "Pull LIVE performance from Meta/Google Ads (spend today, conversions, CPA, ROAS, "
                 "CTR, clicks, impressions). Records metrics + exports performance.csv/xlsx. "
                 "Needs platform connected. Optionally pass campaign name to scope.",
                 {"platform": {"type": "string"}, "campaign": {"type": "string"}},
                 ["platform"]),
            tool("optimize_budget",
                 "Given performance, recommend reallocating / pausing / scaling spend. Any change to "
                 "live spend is routed through approval.",
                 {"campaign": {"type": "string"}, "performance": {"type": "string"}},
                 ["campaign"]),
            tool("campaign_report",
                 "Compile a campaign performance report from KPIs + known metrics. Publishes Excel + "
                 "CSV and saves a summary to memory.",
                 {"campaign": {"type": "string"}},
                 ["campaign"]),
            tool("campaign_status",
                 "Summarise active campaigns and how they're tracking against their KPI targets.",
                 {}),
            tool("coordinate_creative",
                 "Write a creative brief (message, formats, do/don'ts, deadline) to hand off to "
                 "content / brand for campaign assets.",
                 {"campaign": {"type": "string"}, "assets": {"type": "array", "items": {"type": "string"}}},
                 ["campaign"]),
        ]

    def _execute_extra(self, name: str, args: dict):
        handlers = {
            "plan_campaign": self._plan_campaign,
            "allocate_budget": self._allocate_budget,
            "build_calendar": self._build_calendar,
            "set_campaign_kpis": self._set_campaign_kpis,
            "launch_campaign": self._launch_campaign,
            "set_guardrails": self._set_guardrails,
            "pause_campaign": self._pause_campaign,
            "check_performance": self._check_performance,
            "optimize_budget": self._optimize_budget,
            "campaign_report": self._campaign_report,
            "campaign_status": self._campaign_status,
            "coordinate_creative": self._coordinate_creative,
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

    # ── Planning ───────────────────────────────────────────────────────────────

    def _plan_campaign(self, args: dict):
        objective = (args.get("objective") or "").strip()
        if not objective:
            return self._err("plan_campaign", "objective required")
        spec = self.llm_json(
            "Design a campaign brief. Return JSON {\"objective\":\"\",\"audience\":\"\","
            "\"channel_mix\":[{\"channel\":\"\",\"role\":\"\"}],\"core_message\":\"\","
            "\"kpis\":[\"\"],\"timeline\":\"\",\"risks\":[\"\"]}.",
            f"Objective: {objective}\nAudience: {args.get('audience','')}\n"
            f"Channels: {', '.join(args.get('channels') or [])}\nBudget: {args.get('budget','')}\n"
            f"Timeline: {args.get('timeline','')}")
        return ({"success": True, "brief": spec,
                 "instruction": "Present the campaign brief clearly; suggest budgeting + KPIs next."},
                {"type": "campaign_planned", "objective": objective, "agent": self.ROLE})

    def _allocate_budget(self, args: dict):
        total = self._to_float(args.get("total_budget"))
        if total is None:
            return self._err("allocate_budget", "total_budget required")
        spec = self.llm_json(
            f"Allocate a {total} budget across channels for this objective. Return JSON "
            "{\"currency\":\"\",\"allocations\":[{\"channel\":\"\",\"amount\":0,\"pct\":0,"
            "\"projected_cac\":\"\",\"projected_leads\":\"\",\"rationale\":\"\"}],\"notes\":\"\"}.",
            f"Objective: {args.get('objective','')}\nChannels: {', '.join(args.get('channels') or [])}")
        rows = [[a.get("channel", ""), a.get("amount", ""), a.get("pct", ""),
                 a.get("projected_cac", ""), a.get("projected_leads", ""), a.get("rationale", "")]
                for a in (spec.get("allocations") or [])]
        manifest = self._publish("Budget allocation",
                                 ["channel", "amount", "pct", "proj_cac", "proj_leads", "rationale"], rows)
        return ({"success": True, "allocation": spec, "artifacts": manifest["files"] if manifest else [],
                 "instruction": "Summarise the split and name the Excel file."},
                {"type": "budget_allocated", "total": total, "agent": self.ROLE,
                 "files": [f["name"] for f in manifest["files"]] if manifest else []})

    def _build_calendar(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("build_calendar", "campaign required")
        weeks = min(int(args.get("weeks") or 4), 12)
        spec = self.llm_json(
            f"Build a {weeks}-week calendar for the campaign. Return JSON "
            "{\"weeks\":[{\"week\":1,\"channel\":\"\",\"activity\":\"\",\"asset\":\"\",\"owner\":\"\"}]}.",
            f"Campaign: {campaign}\nChannels: {', '.join(args.get('channels') or [])}")
        rows = [[w.get("week", ""), w.get("channel", ""), w.get("activity", ""),
                 w.get("asset", ""), w.get("owner", "")] for w in (spec.get("weeks") or [])]
        manifest = self._publish(f"Calendar — {campaign}",
                                 ["week", "channel", "activity", "asset", "owner"], rows)
        return ({"success": True, "weeks": len(rows), "artifacts": manifest["files"] if manifest else [],
                 "instruction": "Summarise the schedule and name the Excel file."},
                {"type": "calendar_built", "campaign": campaign, "agent": self.ROLE,
                 "files": [f["name"] for f in manifest["files"]] if manifest else []})

    # ── KPIs → OKR system ───────────────────────────────────────────────────────

    def _set_campaign_kpis(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        kpis = args.get("kpis") or []
        if not campaign or not kpis:
            return self._err("set_campaign_kpis", "campaign and kpis required")
        key_results = []
        for k in kpis:
            if not k.get("metric"):
                continue
            key_results.append({
                "description": k["metric"],
                "target_value": self._to_float(k.get("target")),
                "current_value": self._to_float(k.get("current")) or 0,
                "unit": k.get("unit"),
            })
        obj = self._okrs.create_objective(
            self.company_id, title=f"Campaign: {campaign}",
            timeframe=args.get("timeframe"), key_results=key_results)
        if not obj:
            return self._err("set_campaign_kpis", "could not create campaign objective")
        return ({"success": True, "objective_id": obj["id"], "kpis": len(key_results),
                 "instruction": "Confirm the KPIs are now tracked as a company objective (OKR)."},
                {"type": "objective_created", "objective_id": obj["id"],
                 "title": obj.get("title"), "agent": self.ROLE})

    # ── Launch / monitor / optimise (integration-gated) ─────────────────────────

    def _launch_campaign(self, args: dict):
        platform = (args.get("platform") or "").strip().lower()
        objective = (args.get("objective") or "").strip()
        budget = self._to_float(args.get("budget"))
        if not platform or not objective or budget is None:
            return self._err("launch_campaign", "platform, objective and budget required")
        from app.services.approval_service import ApprovalService
        approval = ApprovalService().request_approval(
            company_id=self.company_id,
            title=f"Launch {platform} campaign: {objective} (₹{budget})",
            type="ads_campaign",
            payload={"platform": platform, "objective": objective, "budget": budget,
                     "audience": args.get("audience"), "creative_angle": args.get("creative_angle"),
                     "requested_by": self.node.get("name")},
            department_id=self._dept_id, risk_level="high", created_by=self.node.get("name"))
        if not approval:
            return self._err("launch_campaign", "could not create approval")
        # Track the campaign + its guardrails so the Guardian can protect it once live.
        guardrails = args.get("guardrails") if isinstance(args.get("guardrails"), dict) else {}
        self._campaigns.create(
            self.company_id, name=objective[:80], platform=platform, objective=objective,
            budget=budget, guardrails=guardrails, department_id=self._dept_id,
            created_by=self.node.get("name"))
        return ({"success": True, "status": "pending_approval", "approval_id": approval["id"],
                 "guardrails_set": bool(guardrails),
                 "message": f"Campaign queued — needs approval before spending ₹{budget} on {platform}. "
                            + ("Guardrails set — Guardian will auto-pause if it bleeds cash."
                               if guardrails else "TIP: set guardrails so it can auto-pause on overspend.")},
                {"type": "approval_requested", "approval_id": approval["id"],
                 "title": approval.get("title"), "risk": "high", "agent": self.ROLE})

    def _set_guardrails(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("set_guardrails", "campaign required")
        rails = {k: self._to_float(args.get(k)) for k in
                 ("max_daily_spend", "max_cpa", "min_roas", "max_spend_no_conv")
                 if args.get(k) is not None}
        if not rails:
            return self._err("set_guardrails", "at least one limit required")
        camp = next((c for c in self._campaigns.get_active(self.company_id)
                     if campaign.lower() in (c.get("name") or "").lower()), None)
        if not camp:
            return self._err("set_guardrails", f"no active campaign matching '{campaign}'")
        self._campaigns.set_guardrails(camp["id"], self.company_id, rails)
        return ({"success": True, "campaign": camp.get("name"), "guardrails": rails,
                 "instruction": "Confirm the safety limits; Guardian now auto-pauses on breach."},
                {"type": "guardrails_set", "campaign": camp.get("name"), "agent": self.ROLE})

    def _pause_campaign(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("pause_campaign", "campaign required")
        camp = next((c for c in self._campaigns.get_active(self.company_id)
                     if campaign.lower() in (c.get("name") or "").lower()), None)
        if not camp:
            return self._err("pause_campaign", f"no active campaign matching '{campaign}'")
        reason = (args.get("reason") or "manual pause by campaign manager")
        self._campaigns.pause(camp["id"], self.company_id, reason)
        plat = self._ads.pause_on_platform_sync(self.company_id, camp)
        return ({"success": True, "campaign": camp.get("name"), "status": "paused",
                 "platform_pause": plat},
                {"type": "campaign_paused", "campaign": camp.get("name"), "agent": self.ROLE})

    def _check_performance(self, args: dict):
        platform = (args.get("platform") or "").strip().lower()
        if not platform:
            return self._err("check_performance", "platform required")
        if platform not in ("meta_ads", "google_ads", "linkedin_ads", "tiktok_ads"):
            return self._err("check_performance", "platform must be meta_ads, google_ads, linkedin_ads, or tiktok_ads")
        if not self.provider_connected(platform):
            return ({"success": False, "status": "not_connected",
                     "message": f"{platform} isn't connected — connect it in Integrations first."},
                    {"type": "connect_tool_suggestion", "provider": platform,
                     "reason": "to read live campaign performance", "agent": self.ROLE})

        name_filter = (args.get("campaign") or "").strip().lower()
        active = self._campaigns.get_active(self.company_id)
        targets = [
            c for c in active
            if (c.get("platform") or "").lower() == platform
            and (not name_filter or name_filter in (c.get("name") or "").lower())
        ]
        if not targets:
            return self._err(
                "check_performance",
                f"no active {platform} campaign"
                + (f" matching '{args.get('campaign')}'" if name_filter else ""),
            )

        rows_out: list[dict] = []
        table_rows: list[list] = []
        for camp in targets:
            metrics = self._ads.fetch_metrics_sync(self.company_id, camp) or {}
            if metrics:
                self._campaigns.record_metrics(camp["id"], self.company_id, metrics)
            guard = evaluate_guardrails(camp.get("guardrails") or {}, metrics)
            row = {
                "campaign": camp.get("name"),
                "platform": platform,
                "metrics": metrics,
                "guardrail_status": guard["severity"],
                "guardrail_breach": guard["breach"],
                "guardrail_reasons": guard["reasons"],
            }
            rows_out.append(row)
            table_rows.append([
                camp.get("name"),
                metrics.get("spend_today", "—"),
                metrics.get("conversions", "—"),
                metrics.get("cpa", "—"),
                metrics.get("roas", "—"),
                metrics.get("ctr", "—"),
                metrics.get("clicks", "—"),
                metrics.get("impressions", "—"),
                guard["severity"],
            ])

        manifest = self._publish(
            f"Live performance — {platform}",
            ["campaign", "spend_today", "conversions", "cpa", "roas", "ctr", "clicks", "impressions", "guardrails"],
            table_rows,
        )

        any_breach = any(r["guardrail_breach"] for r in rows_out)
        return ({
            "success": True,
            "platform": platform,
            "campaigns_checked": len(rows_out),
            "performance": rows_out,
            "artifacts": manifest["files"] if manifest else [],
            "instruction": (
                "Present live metrics from the ad platform (not estimates). "
                "Name the exported CSV/Excel file. "
                + ("⚠️ Guardrail breach detected — recommend pause or budget review." if any_breach else "")
            ),
        }, {
            "type": "performance_checked",
            "platform": platform,
            "count": len(rows_out),
            "agent": self.ROLE,
        })

    def _optimize_budget(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("optimize_budget", "campaign required")
        rec = self.llm_json(
            "Recommend budget optimisation. Return JSON {\"moves\":[{\"channel\":\"\",\"action\":"
            "\"scale|pause|hold|reallocate\",\"reason\":\"\"}],\"summary\":\"\"}.",
            f"Campaign: {campaign}\nPerformance: {args.get('performance','(not provided)')}")
        return ({"success": True, "recommendation": rec,
                 "instruction": "Present moves; note that changing live spend needs approval."},
                {"type": "optimization_recommended", "campaign": campaign, "agent": self.ROLE})

    # ── Reporting / status / creative ───────────────────────────────────────────

    def _campaign_report(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("campaign_report", "campaign required")
        okrs = self._okrs.get_okrs(self.company_id, "active")
        match = next((o for o in okrs if campaign.lower() in (o.get("title") or "").lower()), None)
        kpi_rows = [[k.get("description"), k.get("current_value"), k.get("target_value"),
                     k.get("unit"), f"{k.get('progress', 0)}%"]
                    for k in (match.get("key_results") if match else [])]
        manifest = self._publish(f"Report — {campaign}",
                                 ["kpi", "current", "target", "unit", "progress"], kpi_rows) if kpi_rows else None
        summary = self.llm_json(
            "Write a short campaign performance report. Return JSON {\"headline\":\"\","
            "\"highlights\":[\"\"],\"concerns\":[\"\"],\"next_steps\":[\"\"]}.",
            f"Campaign: {campaign}\nKPIs: {kpi_rows}")
        try:
            self._memory.save(self.company_id, "agent_work",
                              title=f"Campaign report: {campaign}",
                              content=f"{campaign} report: {summary.get('headline','')}",
                              source=f"agent:{self.ROLE}",
                              department_id=self._dept_id, agent_id=self._agent_id)
        except Exception:
            pass
        return ({"success": True, "report": summary,
                 "artifacts": manifest["files"] if manifest else [],
                 "instruction": "Present the report; name the Excel file if one was produced."},
                {"type": "campaign_reported", "campaign": campaign, "agent": self.ROLE})

    def _campaign_status(self, args: dict):
        okrs = self._okrs.get_okrs(self.company_id, "active")
        campaigns = [{"campaign": o.get("title"), "progress": o.get("progress", 0),
                      "key_results": len(o.get("key_results", []))}
                     for o in okrs if (o.get("title") or "").lower().startswith("campaign:")]
        return ({"active_campaigns": campaigns, "count": len(campaigns),
                 "instruction": "Summarise each campaign and how it's tracking."},
                {"type": "campaign_status_fetched", "count": len(campaigns), "agent": self.ROLE})

    def _coordinate_creative(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("coordinate_creative", "campaign required")
        brief = self.llm_json(
            "Write a creative brief for content/brand. Return JSON {\"message\":\"\",\"tone\":\"\","
            "\"formats\":[\"\"],\"dos\":[\"\"],\"donts\":[\"\"],\"deadline\":\"\"}.",
            f"Campaign: {campaign}\nAssets needed: {', '.join(args.get('assets') or [])}")
        return ({"success": True, "creative_brief": brief,
                 "instruction": "Present the creative brief; it can be handed to content/brand."},
                {"type": "creative_briefed", "campaign": campaign, "agent": self.ROLE})

    # ── Internals ───────────────────────────────────────────────────────────────

    def _publish(self, title: str, headers: list[str], rows: list[list]) -> dict | None:
        if not rows:
            return None
        manifest = self._files.write_table(
            self.company_id, agent_role=self.ROLE, department_id=self._dept_id,
            title=title, headers=headers, rows=rows)
        self._artifacts.append(manifest)
        return manifest

    @staticmethod
    def _to_float(v):
        try:
            return float(v) if v is not None and str(v).strip() != "" else None
        except (TypeError, ValueError):
            return None

    def _err(self, tool_name: str, msg: str):
        return {"error": msg}, {"type": "error", "tool": tool_name, "agent": self.ROLE}

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        base = super()._result(output, actions, delegations)
        if self._artifacts:
            base["artifacts"] = self._artifacts
            names = sorted({f["name"] for a in self._artifacts for f in a.get("files", [])})
            if names and ".xlsx" not in output:
                base["output"] = base["output"].rstrip() + "\n\n**Files:** " + ", ".join(names)
        return base
