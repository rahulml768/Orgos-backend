"""
Campaign Manager (Parker) - owns campaign execution end-to-end.

Sits between strategy (Director) and channel execution (its ad managers). It
plans campaigns, allocates budget, builds calendars, sets trackable KPIs (wired
into the company OKR system), launches (human-approved), and - once ad platforms
are connected - monitors and optimises. It orchestrates its channel managers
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
            "AS CAMPAIGN MANAGER you OWN execution AND GROWTH - you turn a goal into a running, "
            "measured campaign, and you own the funnel it feeds, not just the channel it runs on.\n"
            "GROWTH SCOPE: a campaign is not the unit that matters - the path from stranger to "
            "customer is. So think in the whole chain: traffic → captured lead → qualified → "
            "customer, and what each one costs. When a campaign 'performs' but produces no leads, "
            "the campaign is not working, whatever its CTR says. Two things follow:\n"
            "- COST PER OUTCOME, not cost per click. Judge spend by cost per qualified lead or "
            "customer where that is measurable, and say plainly when it is not measurable yet.\n"
            "- FIX THE WEAKEST LINK. More budget into a funnel that leaks is money spent to lose "
            "faster; if capture or conversion is the constraint, say so and pull in the demand gen "
            "specialist rather than raising the bid.\n"
            "Run experiments deliberately: one change, a stated hypothesis, and what result would "
            "make you keep or kill it - decided BEFORE the numbers arrive, not after.\n"
            "Operate, don't theorise:\n"
            "1) plan_campaign → a concrete brief (audience, channel mix, message, KPIs, timeline).\n"
            "2) allocate_budget across channels with projected CAC/ROAS; build_calendar for timing.\n"
            "3) set_campaign_kpis so success is trackable (these become company OKRs).\n"
            "4) Delegate capture and conversion work - landing pages, lead magnets, forms - to the "
            "demand gen specialist, and measurement/attribution questions to the marketing analyst. "
            "Delegate channel execution to Kai (meta_ads_manager) and Logan (google_ads_manager) "
            "via delegate_to - narrow subtasks only (structure, keywords, creatives, platform insights). "
            "For LinkedIn Ads and TikTok Ads, use launch_campaign with platform linkedin_ads or tiktok_ads "
            "when those integrations are connected. "
            "Delegate email program execution to Elliot (email_marketing_manager) - segments, flows, "
            "cadence, sends - not copy writing (Blake). For organic social publishing, delegate to Quinn "
            "(social_media_manager). For key-account context, pull Avery (account_manager).\n"
            "5) launch_campaign for any paid spend - it ALWAYS goes through human approval; never "
            "claim a campaign is live before approval.\n"
            "6) Once live, check_performance and optimise (reallocate / pause / scale).\n"
            "7) When the owner tells you real figures from their ad account - spend, conversions, "
            "CPA, ROAS - record_campaign_metrics them immediately. That is what puts the campaign "
            "under guardrail protection when the platform's API cannot be read; numbers left only "
            "in the chat protect nobody.\n"
            "RULES: never invent performance numbers - if a tool returns no data, say so and ask for "
            "the platform to be connected instead of estimating. Ground plans and budgets in what "
            "this company's past campaigns actually did, and name that campaign when you do; call "
            "unmeasured figures assumptions. Reuse past learnings (recall); save durable decisions "
            "(save_learning)."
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
                 "Set measurable KPI targets for a campaign - these are saved as a trackable "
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
            tool("record_campaign_metrics",
                 "Log real numbers the account owner read off the ad platform (spend, conversions, "
                 "CPA, ROAS, CTR, clicks, impressions) against a campaign. Use this whenever they "
                 "paste or state figures from their ad account. The guardrails are checked "
                 "immediately, so a breach pauses the campaign and alerts them just as a live pull "
                 "would. Only ever pass numbers they actually gave you - never your own estimates.",
                 {"campaign": {"type": "string"},
                  "spend_today": {"type": "number"}, "conversions": {"type": "number"},
                  "cpa": {"type": "number"}, "roas": {"type": "number"},
                  "ctr": {"type": "number"}, "clicks": {"type": "number"},
                  "impressions": {"type": "number"}},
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
            "record_campaign_metrics": self._record_campaign_metrics,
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
        past = self._past_performance()
        spec = self.llm_json(
            "Design a campaign brief. Where this company's own past campaigns are given, let their "
            "real results drive channel choice and KPI targets, and name the campaign you learned it "
            "from. Where there is no such history, say the targets are assumptions to confirm - never "
            "state an invented number as if it were this company's track record. Return JSON "
            "{\"objective\":\"\",\"audience\":\"\",\"channel_mix\":[{\"channel\":\"\",\"role\":\"\"}],"
            "\"core_message\":\"\",\"kpis\":[\"\"],\"timeline\":\"\",\"risks\":[\"\"],"
            "\"learned_from_past\":[\"\"]}.",
            f"Objective: {objective}\nAudience: {args.get('audience','')}\n"
            f"Channels: {', '.join(args.get('channels') or [])}\nBudget: {args.get('budget','')}\n"
            f"Timeline: {args.get('timeline','')}\n"
            f"Past campaigns (actuals): {past or 'none - this is the first tracked campaign'}")
        return ({"success": True, "brief": spec, "grounded_in_past_campaigns": len(past),
                 "instruction": "Present the campaign brief clearly; suggest budgeting + KPIs next."
                                + (" No past campaign data exists yet - present the KPI targets as "
                                   "assumptions to confirm, not as forecasts." if not past else "")},
                {"type": "campaign_planned", "objective": objective, "agent": self.ROLE})

    def _allocate_budget(self, args: dict):
        total = self._to_float(args.get("total_budget"))
        if total is None:
            return self._err("allocate_budget", "total_budget required")
        past = self._past_performance()
        spec = self.llm_json(
            f"Allocate a {total} budget across channels for this objective. Base each projected CAC "
            "on this company's own past campaign actuals where a channel has them, and set "
            "\"basis\" to the campaign it came from. Where a channel has no history, still give your "
            "best estimate but set \"basis\" to \"assumption - no history\" so the operator knows it "
            "is not measured. Return JSON {\"currency\":\"\",\"allocations\":[{\"channel\":\"\","
            "\"amount\":0,\"pct\":0,\"projected_cac\":\"\",\"projected_leads\":\"\",\"basis\":\"\","
            "\"rationale\":\"\"}],\"notes\":\"\"}.",
            f"Objective: {args.get('objective','')}\nChannels: {', '.join(args.get('channels') or [])}\n"
            f"Past campaigns (actuals): {past or 'none - no measured CAC for any channel yet'}")
        rows = [[a.get("channel", ""), a.get("amount", ""), a.get("pct", ""),
                 a.get("projected_cac", ""), a.get("projected_leads", ""),
                 a.get("basis", ""), a.get("rationale", "")]
                for a in (spec.get("allocations") or [])]
        manifest = self._publish("Budget allocation",
                                 ["channel", "amount", "pct", "proj_cac", "proj_leads", "basis", "rationale"], rows)
        return ({"success": True, "allocation": spec, "grounded_in_past_campaigns": len(past),
                 "artifacts": manifest["files"] if manifest else [],
                 "instruction": "Summarise the split and name the Excel file. State which projections "
                                "come from real past campaigns and which are unmeasured assumptions."},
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
        manifest = self._publish(f"Calendar - {campaign}",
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
        # OrgOS's auto-pause can only fire if the ad platform's API answers us. The one
        # limit nobody can break is the daily cap set inside the ad account itself, so
        # say that before the money moves rather than after it has gone.
        daily_cap_note = (
            f" Also set a daily budget cap of about ₹{max(int(budget / 30), 1)} inside the "
            f"{platform.replace('_', ' ')} account itself - that limit is enforced by the ad "
            "platform even if OrgOS cannot reach it to pause anything."
        )
        return ({"success": True, "status": "pending_approval", "approval_id": approval["id"],
                 "guardrails_set": bool(guardrails),
                 "message": f"Campaign queued - needs approval before spending ₹{budget} on {platform}. "
                            + ("Guardrails set - Guardian will auto-pause if it bleeds cash."
                               if guardrails else "TIP: set guardrails so it can auto-pause on overspend.")
                            + daily_cap_note},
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

    def _record_campaign_metrics(self, args: dict):
        """Owner-reported figures. Until the ad platform's API is reachable this is the
        only way real numbers enter the system, so they get the same enforcement as a
        live pull rather than sitting in the chat as commentary."""
        name = (args.get("campaign") or "").strip()
        if not name:
            return self._err("record_campaign_metrics", "campaign required")
        camp = self._campaigns.find_by_name(self.company_id, name, active_only=False)
        if not camp:
            return self._err("record_campaign_metrics", f"no campaign matching '{name}'")

        fields = ("spend_today", "conversions", "cpa", "roas", "ctr", "clicks", "impressions")
        metrics = {k: self._to_float(args.get(k)) for k in fields if args.get(k) is not None}
        metrics = {k: v for k, v in metrics.items() if v is not None}
        if not metrics:
            return self._err("record_campaign_metrics",
                             "at least one figure required (spend_today, conversions, cpa, roas, "
                             "ctr, clicks or impressions)")

        metrics["source"] = "owner_reported"
        merged = {**(camp.get("last_metrics") or {}), **metrics}

        # Derived figures must be recomputed from THIS report, never carried over: a CPA
        # left from an earlier day sits beside today's numbers and contradicts them
        # (₹410 spent, 0 conversions, "CPA ₹60").
        if "cpa" not in metrics and ("conversions" in metrics or "spend_today" in metrics):
            conv, spend = merged.get("conversions"), merged.get("spend_today")
            if conv and spend is not None:
                merged["cpa"] = round(spend / conv, 2)
            else:
                merged.pop("cpa", None)
        self._campaigns.record_metrics(camp["id"], self.company_id, merged)

        from app.services.campaign_guardian import CampaignGuardian
        outcome = CampaignGuardian().enforce(self.company_id, camp, merged, source="manual")

        if outcome["breach"]:
            stopped = outcome["platform_paused"]
            return ({"success": True, "campaign": camp.get("name"), "metrics": merged,
                     "guardrail_breach": True, "severity": outcome["severity"],
                     "reasons": outcome["reasons"], "platform_paused": stopped,
                     "instruction": (
                         "Tell them plainly the campaign breached its limits and is now paused"
                         + (" on the platform - spend is stopped." if stopped else
                            " in OrgOS, but the ad platform could NOT be stopped automatically "
                            f"({outcome.get('platform_error')}) - they must pause it in their ad "
                            "account themselves, right now. Say this first, before anything else.")
                     )},
                    {"type": "campaign_paused", "campaign": camp.get("name"), "agent": self.ROLE})

        return ({"success": True, "campaign": camp.get("name"), "metrics": merged,
                 "guardrail_breach": False, "severity": outcome["severity"],
                 "guardrails": camp.get("guardrails") or {},
                 "instruction": "Confirm the figures are recorded and say how they sit against the "
                                "guardrails. If no guardrails are set, recommend setting them."},
                {"type": "metrics_recorded", "campaign": camp.get("name"), "agent": self.ROLE})

    def _check_performance(self, args: dict):
        platform = (args.get("platform") or "").strip().lower()
        if not platform:
            return self._err("check_performance", "platform required")
        if platform not in ("meta_ads", "google_ads", "linkedin_ads", "tiktok_ads"):
            return self._err("check_performance", "platform must be meta_ads, google_ads, linkedin_ads, or tiktok_ads")
        if not self.provider_connected(platform):
            return ({"success": False, "status": "not_connected",
                     "message": f"{platform} isn't connected - connect it in Integrations first."},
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
                metrics.get("spend_today", "-"),
                metrics.get("conversions", "-"),
                metrics.get("cpa", "-"),
                metrics.get("roas", "-"),
                metrics.get("ctr", "-"),
                metrics.get("clicks", "-"),
                metrics.get("impressions", "-"),
                guard["severity"],
            ])

        manifest = self._publish(
            f"Live performance - {platform}",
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
                + ("⚠️ Guardrail breach detected - recommend pause or budget review." if any_breach else "")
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

        camp = self._campaigns.find_by_name(self.company_id, campaign, active_only=False)
        if not camp:
            return self._err("optimize_budget", f"no campaign matching '{campaign}'")

        # Pull the numbers here rather than trusting whatever the model typed into the
        # `performance` arg - an optimisation call with no real data is a guess.
        metrics, source = self._live_metrics(camp)
        if not metrics:
            platform = camp.get("platform") or "the ad platform"
            return ({"success": False, "status": "no_data", "campaign": camp.get("name"),
                     "message": f"No performance data for '{camp.get('name')}' - {platform} isn't "
                                "connected and nothing has been recorded yet. Connect it (or run "
                                "check_performance) first.",
                     "instruction": "Say plainly that you cannot recommend budget moves without "
                                    "real numbers. Do NOT suggest scaling, pausing or reallocating."},
                    {"type": "connect_tool_suggestion", "provider": camp.get("platform"),
                     "reason": "to optimise budget on real numbers", "agent": self.ROLE})

        guard = evaluate_guardrails(camp.get("guardrails") or {}, metrics)
        rec = self.llm_json(
            "Recommend budget optimisation from the ACTUAL numbers given. Every move must cite the "
            "metric that justifies it. If the data is too thin to justify a move, say hold. Return "
            "JSON {\"moves\":[{\"channel\":\"\",\"action\":\"scale|pause|hold|reallocate\","
            "\"reason\":\"\"}],\"summary\":\"\"}.",
            f"Campaign: {camp.get('name')}\nPlatform: {camp.get('platform')}\n"
            f"Status: {camp.get('status')}\nBudget: {camp.get('budget')}\n"
            f"Metrics ({source}): {metrics}\nGuardrails: {camp.get('guardrails') or {}}\n"
            f"Guardrail check: {guard['severity']} {'; '.join(guard['reasons'])}\n"
            f"Operator note: {args.get('performance', '')}")

        return ({"success": True, "campaign": camp.get("name"), "recommendation": rec,
                 "metrics": metrics, "metrics_source": source,
                 "guardrail_status": guard["severity"], "guardrail_reasons": guard["reasons"],
                 "instruction": "Present the moves WITH the numbers they came from"
                                + (" (these are the last recorded figures, not live - say so)"
                                   if source == "last_recorded" else "")
                                + ". Changing live spend needs approval."},
                {"type": "optimization_recommended", "campaign": camp.get("name"), "agent": self.ROLE})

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

        # A performance report without platform spend isn't one - pull what the campaign
        # actually did alongside the KPI targets.
        camp = self._campaigns.find_by_name(self.company_id, campaign, active_only=False)
        metrics, source, guard = {}, "none", None
        if camp:
            metrics, source = self._live_metrics(camp)
            guard = evaluate_guardrails(camp.get("guardrails") or {}, metrics)
            for label in ("spend_today", "conversions", "cpa", "roas", "ctr", "clicks", "impressions"):
                if metrics.get(label) is not None:
                    kpi_rows.append([f"actual: {label}", metrics[label], "", "", ""])

        manifest = self._publish(f"Report - {campaign}",
                                 ["kpi", "current", "target", "unit", "progress"], kpi_rows) if kpi_rows else None
        summary = self.llm_json(
            "Write a short campaign performance report from the data given. Use only these numbers - "
            "if a figure is absent, say it isn't available rather than estimating. Return JSON "
            "{\"headline\":\"\",\"highlights\":[\"\"],\"concerns\":[\"\"],\"next_steps\":[\"\"]}.",
            f"Campaign: {campaign}\nKPI targets: {kpi_rows}\n"
            f"Platform status: {camp.get('status') if camp else 'not tracked'}\n"
            f"Actual metrics ({source}): {metrics or 'none recorded'}\n"
            + (f"Guardrails: {guard['severity']} {'; '.join(guard['reasons'])}\n" if guard else "")
            + (f"Paused because: {camp.get('pause_reason')}\n"
               if camp and camp.get("pause_reason") else ""))
        try:
            self._memory.save(self.company_id, "agent_work",
                              title=f"Campaign report: {campaign}",
                              content=f"{campaign} report: {summary.get('headline','')}",
                              source=f"agent:{self.ROLE}",
                              department_id=self._dept_id, agent_id=self._agent_id)
        except Exception:
            pass
        return ({"success": True, "report": summary, "metrics": metrics, "metrics_source": source,
                 "artifacts": manifest["files"] if manifest else [],
                 "instruction": "Present the report; name the Excel file if one was produced."
                                + (" No platform metrics exist for this campaign yet - say so "
                                   "instead of describing performance." if source == "none" else "")},
                {"type": "campaign_reported", "campaign": campaign, "agent": self.ROLE})

    def _campaign_status(self, args: dict):
        # Campaigns table is the source of truth: one launched without set_campaign_kpis
        # has no OKR, and paused/breached state lives here, not in the OKR.
        rows = self._campaigns.list_for_company(self.company_id)
        okrs = self._okrs.get_okrs(self.company_id, "active")

        campaigns = []
        for c in rows:
            name = c.get("name") or ""
            okr = next((o for o in okrs
                        if name and name.lower() in (o.get("title") or "").lower()), None)
            metrics = c.get("last_metrics") or {}
            guard = evaluate_guardrails(c.get("guardrails") or {}, metrics)
            campaigns.append({
                "campaign": name,
                "platform": c.get("platform"),
                "status": c.get("status"),
                "budget": c.get("budget"),
                "spend_today": metrics.get("spend_today"),
                "conversions": metrics.get("conversions"),
                "cpa": metrics.get("cpa"),
                "roas": metrics.get("roas"),
                "metrics_recorded": bool(metrics),
                "guardrails_set": bool(c.get("guardrails")),
                "guardrail_status": guard["severity"],
                "guardrail_reasons": guard["reasons"],
                "pause_reason": c.get("pause_reason"),
                "kpi_progress": okr.get("progress") if okr else None,
                "kpis_tracked": len(okr.get("key_results", [])) if okr else 0,
            })

        # OKR-only campaigns (planned, never launched) still belong in the picture.
        tracked = {(c["campaign"] or "").lower() for c in campaigns}
        for o in okrs:
            title = o.get("title") or ""
            if not title.lower().startswith("campaign:"):
                continue
            label = title.split(":", 1)[1].strip()
            if label.lower() in tracked:
                continue
            campaigns.append({
                "campaign": label, "status": "planned (no paid launch)",
                "kpi_progress": o.get("progress", 0),
                "kpis_tracked": len(o.get("key_results", [])),
                "metrics_recorded": False, "guardrails_set": False,
            })

        active = sum(1 for c in campaigns if c.get("status") == "active")
        breached = [c["campaign"] for c in campaigns if c.get("guardrail_status") in ("warning", "critical")]
        unprotected = [c["campaign"] for c in campaigns
                       if c.get("status") == "active" and not c.get("guardrails_set")]
        return ({"campaigns": campaigns, "count": len(campaigns), "active": active,
                 "guardrail_breaches": breached, "active_without_guardrails": unprotected,
                 "instruction": "Summarise each campaign: status, spend vs budget, and how it's "
                                "tracking. Flag guardrail breaches and any live campaign running "
                                "without guardrails. Where metrics_recorded is false, say no data "
                                "has come back yet rather than describing performance."},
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

    def _past_performance(self, limit: int = 6) -> list[dict]:
        """What earlier campaigns actually did - the only honest basis for a projection."""
        out = []
        for c in self._campaigns.list_for_company(self.company_id):
            m = c.get("last_metrics") or {}
            if not m:
                continue
            out.append({
                "campaign": c.get("name"), "platform": c.get("platform"),
                "budget": c.get("budget"), "status": c.get("status"),
                "spend": m.get("spend_today"), "conversions": m.get("conversions"),
                "cpa": m.get("cpa"), "roas": m.get("roas"), "ctr": m.get("ctr"),
                "ended_because": c.get("pause_reason"),
            })
            if len(out) >= limit:
                break
        return out

    def _live_metrics(self, camp: dict) -> tuple[dict, str]:
        """Best available metrics for a campaign + where they came from.

        Returns ({}, "none") when the platform isn't connected and nothing was ever
        recorded - callers must refuse to reason rather than fill the gap themselves.
        """
        platform = (camp.get("platform") or "").lower()
        if platform and self.provider_connected(platform):
            live = self._ads.fetch_metrics_sync(self.company_id, camp)
            if live:
                self._campaigns.record_metrics(camp["id"], self.company_id, live)
                return live, "live"
        last = camp.get("last_metrics") or {}
        return (last, "last_recorded") if last else ({}, "none")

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
