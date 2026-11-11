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

import math
from decimal import Decimal, InvalidOperation

from app.agents.base import EmployeeAgent, tool
from app.repositories.okr_repository import OkrRepository
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.company_repository import CompanyRepository
from app.services.analytics.ads_platform_service import AdsPlatformService
from app.services.campaign_guardian import evaluate_guardrails
from app.core.logger import get_logger

log = get_logger(__name__)

# Ad platforms this manager can launch on / monitor once connected via Pipedream.
AD_PROVIDERS = ("meta_ads", "google_ads", "linkedin_ads", "tiktok_ads")


class CampaignManager(EmployeeAgent):
    ROLE = "campaign_manager"

    def __init__(self, company_id: str, node: dict, *, depth: int = 0):
        super().__init__(company_id, node, depth=depth)
        # Lazy, to keep the agents package out of an import cycle - see
        # ResearchAnalyst.__init__ for the whole story. Short version: this service
        # imports marketing.schemas, marketing/__init__ imports every agent, and every
        # agent imported this service, so whoever got there first decided whether it
        # worked. The proactive review got there first and lost, silently, every morning.
        from app.services.analytics.research_deliverable_service import (
            ResearchDeliverableService,
        )

        self._files = ResearchDeliverableService()
        self._okrs = OkrRepository()
        self._campaigns = CampaignRepository()
        self._ads = AdsPlatformService()
        self._artifacts: list[dict] = []

    # ── Role framing ──────────────────────────────────────────────────────────

    def _delegated_task_suffix(self) -> str:
        # Only when she is running a part of the week's plan as the paid and campaign lead
        # (set by the step runner). Asked by the director in chat she plans, budgets and
        # launches through her own tools as before.
        if getattr(self, "_leading", False) and self._children:
            return (
                "\n\nThis is your team's part of a plan. Give each part of it to whoever "
                "owns it with delegate_to - a landing page to Sage, an email to Elliot, ad "
                "structure to Kai or Logan - one delegation per part: a task with two parts "
                "is two delegations. Hand back what they made in full. Nothing is launched "
                "and no budget is set from here; you prepare, and a launch goes to the "
                "founder for approval.")
        return super()._delegated_task_suffix()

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
            "(social_media_manager). For existing customers, pull Elliot (email_marketing_manager).\n"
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
            "unmeasured figures assumptions. A campaign-plan request is NOT permission to choose "
            "the founder's budget or persist made-up KPI targets: do not call allocate_budget unless "
            "the amount came from the request, company memory, or real campaign data, and do not call "
            "set_campaign_kpis until the targets have the same grounding or the founder confirms them. "
            "Leave unknown amounts/targets TBD and recommend what must be decided; never turn a sample "
            "scenario into company data. Reuse past learnings (recall); save durable decisions "
            "(save_learning)."
        )

    # ── Tools ─────────────────────────────────────────────────────────────────

    def _extra_tools(self) -> list:
        tools = [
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
                  "budget_currency": {"type": "string", "description": "Known ISO currency from the request or account; leave unknown currency unset."},
                  "channels": {"type": "array", "items": {"type": "string"}},
                  "objective": {"type": "string"}},
                 ["total_budget"]),
            tool("build_calendar",
                 "Build a week-by-week campaign calendar (channel, activity, asset, owner). "
                 "Saves assigned production tasks and linked calendar drafts, plus Excel/CSV.",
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
                 "Guardian can auto-pause it if it bleeds cash. platform: meta_ads|google_ads|"
                 "linkedin_ads|tiktok_ads. For google_ads pass landing_url plus optional "
                 "keywords/headlines/descriptions so approval can create the Search+RSA objects.",
                 {"platform": {"type": "string"}, "objective": {"type": "string"},
                  "budget": {"type": "string", "description": "Amount in the connected account's currency; never assume USD."}, "audience": {"type": "string"},
                  "budget_period": {"type": "string", "enum": ["daily", "monthly"]},
                  "campaign_name": {"type": "string"},
                  "campaign_type": {"type": "string", "enum": ["search", "display", "performance_max"]},
                  "locations": {"type": "array", "items": {"type": "string"}},
                  "conversion_goal": {"type": "string"},
                  "bidding_strategy": {"type": "string"},
                  "negative_keywords": {"type": "array", "items": {"type": "string"}},
                  "long_headline": {"type": "string"},
                  "business_name": {"type": "string"},
                  "creative_angle": {"type": "string"},
                  "landing_url": {"type": "string", "description": "Landing page URL (needed for Google Ads create)"},
                  "keywords": {"type": "array", "items": {"type": "string"}},
                  "headlines": {"type": "array", "items": {"type": "string"}},
                  "descriptions": {"type": "array", "items": {"type": "string"}},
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
            tool("funnel_analysis",
                 "Analyse the acquisition funnel from REAL lead data: how many leads entered, "
                 "qualified, were contacted, and converted - and which STEP leaks the most. "
                 "Returns the stage-by-stage conversion with the weakest step flagged and a fix "
                 "for it. Grounded in the leads table, not a guess. Use to find where the funnel "
                 "is losing people.",
                 {"period_days": {"type": "integer", "description": "Look-back window, default 30"}},
                 []),
            tool("acquisition_breakdown",
                 "Break down where leads and customers actually come from - by source, with each "
                 "source's share and how well it CONVERTS (not just volume). From the real leads "
                 "table. Names the best source to double down on and the worst to question. Use "
                 "to decide where acquisition spend should go.",
                 {"period_days": {"type": "integer", "description": "Look-back window, default 30"}},
                 []),
            tool("ab_test",
                 "Set up an A/B test (what to vary - headline, CTA, pricing, form - and the "
                 "success metric), OR, when given each variant's real numbers, call the winner "
                 "with an honest read on whether the difference is meaningful or just noise. Never "
                 "declares a winner on a tiny sample.",
                 {"element": {"type": "string", "description": "What's being tested, e.g. landing page headline"},
                  "variants": {"type": "array", "items": {"type": "object"},
                               "description": "Optional: [{name, visitors, conversions}] to score a finished test"},
                  "metric": {"type": "string", "description": "Success metric, e.g. demo bookings"}},
                 ["element"]),
            tool("growth_experiments",
                 "Propose and prioritise growth experiments (free trial, referral, exit-intent, "
                 "pricing change, Product Hunt, webinar) for a goal - each with the hypothesis, "
                 "the metric it moves, and effort vs expected impact. A prioritised backlog for "
                 "the founder to pick from, not measured results.",
                 {"goal": {"type": "string"}, "current_state": {"type": "string", "description": "Optional current metrics"}},
                 ["goal"]),
            tool("retention_plan",
                 "Plan lifecycle/retention campaigns for EXISTING users, not just acquisition: "
                 "welcome, onboarding, re-engagement, upsell, feature announcements, newsletter - "
                 "sequenced by lifecycle stage, each with its trigger and goal. A plan to hand to "
                 "the email specialist.",
                 {"product": {"type": "string"}, "stages": {"type": "array", "items": {"type": "string"},
                              "description": "Optional lifecycle stages to focus on"}},
                 []),
        ]
        from app.agents.marketing.google_campaign_schema import campaign_fields
        for entry in tools:
            if entry["function"]["name"] == "launch_campaign":
                entry["function"]["parameters"]["properties"].update(campaign_fields())
        return tools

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
            "funnel_analysis": self._funnel_analysis,
            "acquisition_breakdown": self._acquisition_breakdown,
            "ab_test": self._ab_test,
            "growth_experiments": self._growth_experiments,
            "retention_plan": self._retention_plan,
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
        from app.utils.money import parse_money
        total, written_currency = parse_money(args.get("total_budget"))
        if total is None or not math.isfinite(total) or total <= 0:
            return self._err("allocate_budget", "total_budget must be a positive finite amount")
        currency = str(args.get("budget_currency") or written_currency or "").strip().upper()
        if written_currency and written_currency != currency:
            return self._err("allocate_budget", "total_budget and budget_currency disagree")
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
            f"Currency: {currency or 'unknown; do not guess'}\n"
            f"Past campaigns (actuals): {past or 'none - no measured CAC for any channel yet'}")
        allocations = spec.get("allocations") if isinstance(spec, dict) else None
        try:
            if not isinstance(allocations, list) or not allocations:
                raise ValueError("no channel allocations returned")
            amounts = [Decimal(str(a["amount"])) for a in allocations]
            if any(not n.is_finite() or n < 0 for n in amounts):
                raise ValueError("channel amounts must be finite and non-negative")
            if abs(sum(amounts) - Decimal(str(total))) > Decimal("0.01"):
                raise ValueError("channel amounts must add up to total_budget")
            channels = [str(a.get("channel") or "").strip().casefold() for a in allocations]
            if not all(channels) or len(set(channels)) != len(channels):
                raise ValueError("each allocation needs a distinct channel")
            requested = {str(c).strip().casefold() for c in args.get("channels") or []}
            if requested and set(channels) != requested:
                raise ValueError("allocations must cover exactly the requested channels")
            for allocation, amount in zip(allocations, amounts):
                allocation["pct"] = float(round(amount / Decimal(str(total)) * 100, 2))
        except (InvalidOperation, ValueError, TypeError, KeyError) as exc:
            return self._err("allocate_budget", f"Invalid generated budget split: {exc}. Regenerate the split.")
        spec["currency"] = currency or None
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
        try:
            weeks = int(args.get("weeks", 4))
            if not 1 <= weeks <= 12:
                raise ValueError()
        except (ValueError, TypeError):
            return self._err("build_calendar", "weeks must be between 1 and 12")
        from app.services.campaign_work import campaign_roster, save_campaign_work
        roster = campaign_roster(self.company_id)
        spec = self.llm_json(
            f"Build a {weeks}-week calendar for the campaign. Return JSON "
            "{\"weeks\":[{\"week\":1,\"channel\":\"\",\"activity\":\"\",\"asset\":\"\",\"owner\":\"\"}]}.",
            f"Campaign: {campaign}\nChannels: {', '.join(args.get('channels') or [])}\n"
            f"Assign owner using an exact role from this active roster: {[n.get('role') for n in roster]}")
        slots = spec.get("weeks") if isinstance(spec, dict) else None
        if not isinstance(slots, list) or not slots or not all(isinstance(s, dict) for s in slots):
            return self._err("build_calendar", "No usable calendar activities were generated")
        work = save_campaign_work(self.company_id, self._dept_id, campaign, slots,
                                  roster=roster, author=self.node.get("name"))
        rows = [[w.get("week", ""), w.get("channel", ""), w.get("activity", ""),
                 w.get("asset", ""), w.get("owner", "")] for w in (spec.get("weeks") or [])]
        manifest = self._publish(f"Calendar - {campaign}",
                                 ["week", "channel", "activity", "asset", "owner"], rows)
        return ({"success": not work["errors"], "weeks": weeks, "activities": len(rows), **work,
                 "artifacts": manifest["files"] if manifest else [],
                 "instruction": "Summarise the schedule and saved task assignments. Tasks are pending production; "
                                "calendar entries are drafts. Report every save/owner error; do not claim failed assignments were saved."},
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
        from app.services.ads_launch import launch_ads_campaign
        website = None
        if not (args.get("landing_url") or args.get("final_url")):
            try:
                website = (CompanyRepository().find_one(id=self.company_id) or {}).get("website")
            except Exception:
                pass
        return launch_ads_campaign(
            company_id=self.company_id, args=args, department_id=self._dept_id,
            created_by=self.node.get("name"), role=self.ROLE, company_website=website,
        )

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
                            " in Agentra, but the ad platform could NOT be stopped automatically "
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
        if not isinstance(brief, dict) or not brief.get("message"):
            return self._err("coordinate_creative", "No usable creative brief was generated")
        from app.services.campaign_work import campaign_roster, save_campaign_work
        roster = campaign_roster(self.company_id)
        assets = args.get("assets") or brief.get("formats") or ["campaign copy"]
        # Assign copy to the writer; design assets need the company's actual designer.
        slots = []
        for asset in assets:
            design = any(word in str(asset).lower() for word in ("image", "banner", "design", "visual", "logo"))
            role = "creative_designer" if design else "content_writer"
            slots.append({"activity": str(asset), "owner": role, "brief": brief, "week": 1})
        work = save_campaign_work(self.company_id, self._dept_id, campaign, slots,
                                  roster=roster, author=self.node.get("name"))
        return ({"success": not work["errors"], "creative_brief": brief, **work,
                 "instruction": "Present the brief and the saved pending assignments. These tasks still need production. "
                                "Report any unavailable owner or save failure explicitly."},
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

    # ── Funnel & acquisition (grounded in the leads table) ──────────────────────

    def _recent_leads(self, days: int) -> list:
        from datetime import datetime, timezone, timedelta
        try:
            from app.repositories.lead_repository import LeadRepository
            rows = LeadRepository().list_for_company(self.company_id, limit=2000)
        except Exception as e:
            log.warning(f"lead read failed: {e}")
            return []
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)

        def _dt(r):
            try:
                return datetime.fromisoformat(str(r.get("captured_at") or r.get("created_at") or "").replace("Z", "+00:00"))
            except Exception:
                return None
        return [r for r in rows if (d := _dt(r)) and d >= cutoff]

    def _funnel_analysis(self, args: dict):
        """The funnel from real lead statuses, and the step that leaks most. Each stage count
        is an actual query, so 'the demo-booking step is where we lose people' is a fact about
        this company, not a generic funnel truism."""
        days = int(args.get("period_days") or 30)
        leads = self._recent_leads(days)
        if not leads:
            return ({"success": True, "period_days": days, "no_data": True,
                     "instruction": "No leads captured in this window, so there is no funnel to "
                                    "analyse yet. Say that plainly - the lead form/capture needs to "
                                    "be live and bringing people in before a funnel exists."},
                    {"type": "funnel_analysis", "leads": 0, "agent": self.ROLE})

        # Status is a progression: new -> qualified -> contacted -> converted. Count each stage
        # as "reached this stage or beyond" so the funnel narrows monotonically.
        order = ["new", "qualified", "contacted", "converted"]
        rank = {s: i for i, s in enumerate(order)}
        reached = {s: 0 for s in order}
        disqualified = 0
        for l in leads:
            st = (l.get("status") or "new").lower()
            if st == "disqualified":
                disqualified += 1
                st = "new"   # they still entered the funnel
            r = rank.get(st, 0)
            for s in order[:r + 1]:
                reached[s] += 1

        stages, prev = [], None
        weakest = None
        for s in order:
            n = reached[s]
            conv = round(n / prev * 100, 1) if prev else 100.0
            drop = round(100 - conv, 1) if prev else 0.0
            stages.append({"stage": s, "count": n, "conversion_from_prev": conv, "drop_pct": drop})
            if prev is not None and (weakest is None or drop > weakest["drop_pct"]):
                weakest = {"step": f"{order[order.index(s)-1]} -> {s}", "drop_pct": drop}
            prev = n if n else prev

        rows = [[st["stage"], st["count"], f"{st['conversion_from_prev']}%",
                 f"{st['drop_pct']}% lost"] for st in stages]
        if disqualified:
            rows.append(["(disqualified)", disqualified, "-", "-"])
        self._publish(f"Funnel - last {days} days", ["stage", "count", "conversion", "drop"], rows)
        return (
            {"success": True, "period_days": days, "total_leads": len(leads), "stages": stages,
             "weakest_step": weakest, "disqualified": disqualified,
             "instruction": "Present the funnel stage by stage with the real counts, then call out "
                            "the WEAKEST step (biggest drop) as where to focus - that is the fix "
                            "with the most leverage. Every number is from the leads table; if a "
                            "stage is 0 because leads aren't being marked through the stages, say "
                            "the tracking needs tightening rather than reading it as a real drop."},
            {"type": "funnel_analysis", "leads": len(leads), "weakest": (weakest or {}).get("step"),
             "agent": self.ROLE},
        )

    def _acquisition_breakdown(self, args: dict):
        """Where leads come from AND which sources convert - volume alone hides that a small
        source may be the best one. All from the real leads table."""
        days = int(args.get("period_days") or 30)
        leads = self._recent_leads(days)
        if not leads:
            return ({"success": True, "no_data": True,
                     "instruction": "No leads in this window, so there's no acquisition data to "
                                    "break down yet. Say so - don't invent source percentages."},
                    {"type": "acquisition_breakdown", "leads": 0, "agent": self.ROLE})
        by_source: dict[str, dict] = {}
        for l in leads:
            src = (l.get("source_detail") or l.get("source") or "unknown").strip() or "unknown"
            d = by_source.setdefault(src, {"leads": 0, "converted": 0})
            d["leads"] += 1
            if (l.get("status") or "").lower() == "converted":
                d["converted"] += 1
        total = len(leads)
        rows_data = []
        for src, d in sorted(by_source.items(), key=lambda x: x[1]["leads"], reverse=True):
            share = round(d["leads"] / total * 100, 1)
            cvr = round(d["converted"] / d["leads"] * 100, 1) if d["leads"] else 0.0
            rows_data.append({"source": src, "leads": d["leads"], "share_pct": share,
                              "converted": d["converted"], "conversion_pct": cvr})
        best_vol = rows_data[0]["source"] if rows_data else None
        best_cvr = max((r for r in rows_data if r["leads"] >= 3), key=lambda r: r["conversion_pct"], default=None)

        rows = [[r["source"], r["leads"], f"{r['share_pct']}%", r["converted"], f"{r['conversion_pct']}%"]
                for r in rows_data]
        self._publish(f"Acquisition sources - last {days} days",
                      ["source", "leads", "share", "converted", "conversion rate"], rows)
        return (
            {"success": True, "period_days": days, "total_leads": total, "by_source": rows_data,
             "highest_volume": best_vol,
             "best_converting": (best_cvr or {}).get("source") if best_cvr else None,
             "instruction": "Present each source with its SHARE and its CONVERSION rate. Name the "
                            "source to double down on - and note if the highest-VOLUME source isn't "
                            "the best-CONVERTING one, because that's where budget usually gets "
                            "misallocated. All real; state nothing about a source not in the table."},
            {"type": "acquisition_breakdown", "sources": len(rows_data), "agent": self.ROLE},
        )

    def _ab_test(self, args: dict):
        """Set up a test, or score a finished one honestly. Given real per-variant numbers it
        computes conversion and flags whether the gap is meaningful or likely noise - it will
        NOT crown a winner off a handful of conversions, which is how false 'winners' ship."""
        element = (args.get("element") or "").strip()
        if not element:
            return self._err("ab_test", "element (what to test) required")
        metric = args.get("metric") or "conversions"
        variants = args.get("variants") or []

        scored = []
        for v in variants:
            if not isinstance(v, dict):
                continue
            name = v.get("name") or v.get("variant") or f"variant {len(scored)+1}"
            vis = self._to_float(v.get("visitors")) or 0
            conv = self._to_float(v.get("conversions")) or 0
            cvr = round(conv / vis * 100, 2) if vis else None
            scored.append({"name": name, "visitors": int(vis), "conversions": int(conv), "cvr_pct": cvr})

        if len(scored) >= 2 and all(s["cvr_pct"] is not None for s in scored):
            scored.sort(key=lambda s: s["cvr_pct"], reverse=True)
            top, second = scored[0], scored[1]
            min_vis = min(s["visitors"] for s in scored)
            total_conv = sum(s["conversions"] for s in scored)
            # Honesty gate: too little data to trust a winner. Rough, but it stops the
            # confident-but-wrong call on 12 visitors that A/B testing is notorious for.
            underpowered = min_vis < 100 or total_conv < 30
            lift = round(top["cvr_pct"] - second["cvr_pct"], 2)
            verdict = ("Not enough data to call it - the sample is too small to tell signal from "
                       "noise. Keep the test running." if underpowered
                       else f"{top['name']} wins: {top['cvr_pct']}% vs {second['cvr_pct']}% (+{lift} pts).")
            rows = [[s["name"], s["visitors"], s["conversions"], f"{s['cvr_pct']}%"] for s in scored]
            self._publish(f"A/B test - {element}", ["variant", "visitors", metric, "conversion"], rows)
            return (
                {"success": True, "element": element, "results": scored, "winner": None if underpowered else top["name"],
                 "underpowered": underpowered, "verdict": verdict,
                 "instruction": "Give the verdict honestly. If underpowered, say the test needs more "
                                "traffic before a winner is real - do NOT declare one. If it's "
                                "conclusive, name the winner and the lift, both from the real "
                                "numbers."},
                {"type": "ab_test", "element": element, "winner": None if underpowered else top["name"],
                 "agent": self.ROLE},
            )

        # No numbers yet -> design the test.
        from app.agents.base import llm
        import json as _json
        try:
            resp = llm([{"role": "system", "content": "You are a growth/CRO specialist. Return only valid JSON."},
                        {"role": "user", "content":
                         f"Design an A/B test for: {element}. Success metric: {metric}.\n"
                         "Return JSON: {\"hypothesis\": str, \"variant_a\": str, \"variant_b\": str, "
                         "\"metric\": str, \"min_sample_per_variant\": int, \"what_to_watch\": [str]}"}],
                       None, 0.4, max_tokens=700)
            raw = resp.choices[0].message.content or "{}"
            import re as _re
            plan = _json.loads(_re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=_re.M).strip())
        except Exception as e:
            return self._err("ab_test", f"Could not design the test: {str(e)[:100]}")
        return (
            {"success": True, "element": element, "test_design": plan, "status": "design - not yet run",
             "instruction": "Present the test design: hypothesis, the two variants, the metric, and "
                            "the minimum sample per variant before a result can be trusted. Offer to "
                            "score it once real numbers come in."},
            {"type": "ab_test", "element": element, "designed": True, "agent": self.ROLE},
        )

    def _growth_experiments(self, args: dict):
        goal = (args.get("goal") or "").strip()
        if not goal:
            return self._err("growth_experiments", "goal required")
        current = args.get("current_state") or ""
        from app.agents.base import llm
        import json as _json, re as _re
        try:
            resp = llm([{"role": "system", "content": "You are a growth lead. Return only valid JSON."},
                        {"role": "user", "content":
                         f"Propose 5-7 growth experiments for this goal: {goal}."
                         + (f" Current state: {current}." if current else "") +
                         " Each with a hypothesis, the metric it moves, effort (low/med/high) and "
                         "expected impact (low/med/high). Order by impact-to-effort.\n"
                         "Return JSON: {\"experiments\": [{\"name\": str, \"hypothesis\": str, "
                         "\"metric\": str, \"effort\": str, \"impact\": str}]}"}],
                       None, 0.5, max_tokens=1400)
            raw = resp.choices[0].message.content or "{}"
            data = _json.loads(_re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=_re.M).strip())
        except Exception as e:
            return self._err("growth_experiments", f"Could not generate experiments: {str(e)[:100]}")
        exps = data.get("experiments") or []
        if not exps:
            return self._err("growth_experiments", "No experiments generated - retry.")
        rows = [[e.get("name"), e.get("hypothesis"), e.get("metric"), e.get("effort"), e.get("impact")] for e in exps]
        self._publish(f"Growth experiments - {goal[:40]}",
                      ["experiment", "hypothesis", "metric", "effort", "impact"], rows)
        return (
            {"success": True, "goal": goal, "experiments": exps, "status": "Backlog - proposals to pick from",
             "instruction": "Present the experiment backlog ordered by impact-to-effort. These are "
                            "PROPOSALS, not results - frame them so, and offer to set up the top one "
                            "as a real A/B test or campaign."},
            {"type": "growth_experiments", "count": len(exps), "agent": self.ROLE},
        )

    def _retention_plan(self, args: dict):
        product = (args.get("product") or "the product").strip()
        stages = args.get("stages") or []
        from app.agents.base import llm
        import json as _json, re as _re
        try:
            resp = llm([{"role": "system", "content": "You are a lifecycle marketing specialist. Return only valid JSON."},
                        {"role": "user", "content":
                         f"Plan lifecycle/retention campaigns for existing users of {product}"
                         + (f", focusing on stages: {', '.join(stages)}" if stages else "") + ".\n"
                         "Cover welcome/onboarding, re-engagement, upsell, feature announcements, "
                         "newsletter. Each: trigger, goal, channel.\n"
                         "Return JSON: {\"campaigns\": [{\"name\": str, \"stage\": str, \"trigger\": str, "
                         "\"goal\": str, \"channel\": str}]}"}],
                       None, 0.5, max_tokens=1400)
            raw = resp.choices[0].message.content or "{}"
            data = _json.loads(_re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=_re.M).strip())
        except Exception as e:
            return self._err("retention_plan", f"Could not build the plan: {str(e)[:100]}")
        camps = data.get("campaigns") or []
        if not camps:
            return self._err("retention_plan", "No campaigns generated - retry.")
        rows = [[c.get("name"), c.get("stage"), c.get("trigger"), c.get("goal"), c.get("channel")] for c in camps]
        self._publish(f"Retention plan - {product[:40]}",
                      ["campaign", "stage", "trigger", "goal", "channel"], rows)
        return (
            {"success": True, "product": product, "campaigns": camps, "status": "Plan - hand to email specialist",
             "instruction": "Present the lifecycle plan grouped by stage. It's a plan to execute, "
                            "not delivered content - offer to have the email specialist (Elliot) "
                            "draft the top-priority sequence."},
            {"type": "retention_plan", "count": len(camps), "agent": self.ROLE},
        )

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
            titles = [a.get("title") for a in self._artifacts if a.get("title")]
            if not any(t in output for t in titles) and ".xlsx" not in output:
                names = sorted({f["name"] for a in self._artifacts for f in a.get("files", [])})
                if names:
                    base["output"] = base["output"].rstrip() + "\n\n**Files:** " + ", ".join(names)
        return base
