"""Meta Ads Manager (Kai) - Facebook & Instagram execution specialist."""

from __future__ import annotations

from app.agents.base import tool
from app.agents.marketing.ads_channel_base import AdsChannelAgent
from app.core.logger import get_logger

log = get_logger(__name__)


class MetaAdsManager(AdsChannelAgent):
    ROLE = "meta_ads_manager"
    PLATFORM = "meta_ads"
    PLATFORM_LABEL = "Meta Ads"

    def _capability_families(self) -> dict:
        """Group the 8 Meta Ads tools by the JOB - build a new campaign before spend, or
        optimise a running account from real data - open the family the task needs and keep
        the rest one open_toolkit call away."""
        return {
            "BUILD": (
                "designing a new campaign before any spend - the campaign structure, the "
                "ad creatives, the audience targeting spec, and the placement budget split",
                # launch_ads_campaign closes this family - see the note in the Google
                # manager: a base tool that belongs to no family never reaches the turn.
                ("build_meta_campaign_structure", "draft_meta_creatives",
                 "design_meta_audience", "meta_placement_plan", "launch_ads_campaign"),
            ),
            "OPTIMIZE": (
                "improving a running account from real data - pull live metrics, audit "
                "account health, propose scale moves, and the creative performance report",
                ("pull_meta_insights", "audit_meta_account", "propose_meta_scale",
                 "meta_creative_report"),
            ),
        }

    def _extra_tools(self) -> list:
        # super() carries launch_ads_campaign - see AdsChannelAgent for why the
        # specialist, not only the director, has to be able to finish the job.
        return super()._extra_tools() + [
            tool(
                "pull_meta_insights",
                "Pull LIVE Meta (Facebook/Instagram) metrics: spend, conversions, CPA, ROAS, "
                "CTR, clicks, impressions. Exports performance CSV/xlsx. Optional campaign name filter.",
                {"campaign": {"type": "string"}},
                [],
            ),
            tool(
                "build_meta_campaign_structure",
                "Blueprint a Meta campaign: objective, campaign -> ad sets -> ads (no spend). "
                "Exports structure table.",
                {
                    "objective": {"type": "string"},
                    "audience": {"type": "string"},
                    "budget": {"type": "string", "description": "Budget amount as text"},
                    "placements": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "e.g. Facebook Feed, Instagram Reels, Stories",
                    },
                },
                ["objective"],
            ),
            tool(
                "draft_meta_creatives",
                "Draft Meta ad copy: primary text, headline, description, CTA, format. "
                "2-3 variants for A/B. Exports creatives CSV.",
                {
                    "campaign": {"type": "string"},
                    "angle": {"type": "string"},
                    "audience": {"type": "string"},
                },
                ["campaign", "angle"],
            ),
            tool(
                "design_meta_audience",
                "Design Meta targeting spec: geo, age, interests, exclusions, lookalike notes. "
                "Exports audience CSV (no live audience creation).",
                {
                    "audience_description": {"type": "string"},
                    "geo": {"type": "string"},
                    "exclude": {"type": "array", "items": {"type": "string"}},
                },
                ["audience_description"],
            ),
            tool(
                "meta_placement_plan",
                "Split Meta budget across placements (Facebook Feed, Stories, Reels, IG Feed). "
                "Platform-only - not cross-channel. Exports placement table.",
                {
                    "campaign": {"type": "string"},
                    "total_budget": {"type": "string", "description": "Total budget amount as text"},
                    "objective": {"type": "string"},
                    "audience": {"type": "string"},
                },
                ["campaign", "total_budget"],
            ),
            tool(
                "audit_meta_account",
                "Meta account health audit: Pixel, CAPI, learning phase, policy risks, tracking gaps. "
                "Checklist + severity. Exports audit CSV. Does not pause or change spend.",
                {
                    "account_context": {"type": "string"},
                    "campaign": {"type": "string"},
                },
                [],
            ),
            tool(
                "propose_meta_scale",
                "Recommend Meta ad-set / campaign scale moves (budget %, audience expand). "
                "Recommendation only - Parker routes live spend changes through approval.",
                {
                    "campaign": {"type": "string"},
                    "performance": {"type": "string"},
                    "goal": {"type": "string", "description": "e.g. scale winners, fix CPA"},
                },
                ["campaign"],
            ),
            tool(
                "meta_creative_report",
                "Creative performance breakdown: top/bottom ads by CTR/CPA, fatigue signals, "
                "refresh priorities. Uses live metrics when connected. Exports creative report CSV.",
                {"campaign": {"type": "string"}},
                ["campaign"],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        shared = super()._execute_extra(name, args)
        if shared is not None:
            return shared
        if name == "pull_meta_insights":
            return self._pull_platform_insights(args, tool_name="meta_insights_pulled")
        if name == "build_meta_campaign_structure":
            return self._build_structure(args)
        if name == "draft_meta_creatives":
            return self._draft_creatives(args)
        if name == "design_meta_audience":
            return self._design_audience(args)
        if name == "meta_placement_plan":
            return self._placement_plan(args)
        if name == "audit_meta_account":
            return self._audit_account(args)
        if name == "propose_meta_scale":
            return self._propose_scale(args)
        if name == "meta_creative_report":
            return self._creative_report(args)
        return None

    # ── Tool handlers ─────────────────────────────────────────────────────────

    def _build_structure(self, args: dict):
        objective = (args.get("objective") or "").strip()
        if not objective:
            return self._err("build_meta_campaign_structure", "objective required")
        placements = ", ".join(args.get("placements") or []) or "Facebook Feed + Instagram Feed/Reels"
        spec = self._llm_json_ctx(
            "Design a Meta Ads campaign structure. Return JSON: "
            '{"campaign":{"name":"","objective":"","budget_type":"daily|lifetime"},'
            '"ad_sets":[{"name":"","audience":"","placement":"","budget":"","optimization":""}],'
            '"ads_per_set":1,"notes":[""]}',
            f"Objective: {objective}\nAudience: {args.get('audience','')}\n"
            f"Budget: {args.get('budget','')}\nPlacements: {placements}",
            recall_query=f"Meta campaign structure {objective}",
        )
        if not spec.get("ad_sets"):
            return self._empty_llm("build_meta_campaign_structure")
        rows = []
        for i, adset in enumerate(spec.get("ad_sets") or [], 1):
            if not isinstance(adset, dict):
                continue
            rows.append([
                i,
                adset.get("name", ""),
                adset.get("audience", ""),
                adset.get("placement", ""),
                adset.get("budget", ""),
                adset.get("optimization", ""),
            ])
        self._publish_table(
            f"Meta structure - {objective[:50]}",
            ["ad_set", "name", "audience", "placement", "budget", "optimization"],
            rows,
        )
        self._auto_save(f"Meta structure for '{objective}': {len(rows)} ad sets, "
                        f"placements={placements[:80]}")
        return (
            {"success": True, "structure": spec,
             "instruction": "Hand to Parker for launch approval - do not claim live."},
            {"type": "meta_structure_built", "agent": self.ROLE},
        )

    def _draft_creatives(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        angle = (args.get("angle") or "").strip()
        if not campaign or not angle:
            return self._err("draft_meta_creatives", "campaign and angle required")
        spec = self._llm_json_ctx(
            'Return JSON {"variants":[{"primary_text":"","headline":"","description":"",'
            '"cta":"","format":"feed|stories|reels"}]} with 2-3 variants.',
            f"Campaign: {campaign}\nAngle: {angle}\nAudience: {args.get('audience','')}",
            recall_query=f"Meta creatives {campaign} brand voice tone",
        )
        if not spec.get("variants"):
            return self._empty_llm("draft_meta_creatives")
        rows = []
        for i, v in enumerate(spec.get("variants") or [], 1):
            if not isinstance(v, dict):
                continue
            rows.append([
                i, v.get("format", ""), v.get("headline", ""), v.get("primary_text", ""),
                v.get("description", ""), v.get("cta", ""),
            ])
        self._publish_table(
            f"Meta creatives - {campaign[:40]}",
            ["variant", "format", "headline", "primary_text", "description", "cta"],
            rows,
        )
        self._auto_save(f"Drafted {len(rows)} Meta creative variants for '{campaign}', angle='{angle[:60]}'")
        return (
            {"success": True, "creatives": spec},
            {"type": "meta_creatives_drafted", "campaign": campaign, "agent": self.ROLE},
        )

    def _design_audience(self, args: dict):
        desc = (args.get("audience_description") or "").strip()
        if not desc:
            return self._err("design_meta_audience", "audience_description required")
        spec = self._llm_json_ctx(
            'Return JSON {"segments":[{"name":"","geo":"","age":"","interests":[],'
            '"exclusions":[],"lookalike_note":""}]}',
            f"Audience: {desc}\nGeo: {args.get('geo','')}\nExclude: {args.get('exclude',[])}",
            recall_query=f"Meta audience targeting {desc} ICP",
        )
        if not spec.get("segments"):
            return self._empty_llm("design_meta_audience")
        rows = []
        for s in spec.get("segments") or []:
            if not isinstance(s, dict):
                continue
            rows.append([
                s.get("name", ""),
                s.get("geo", ""),
                s.get("age", ""),
                ", ".join(s.get("interests") or []),
                ", ".join(s.get("exclusions") or []),
                s.get("lookalike_note", ""),
            ])
        self._publish_table(
            "Meta audience spec",
            ["segment", "geo", "age", "interests", "exclusions", "lookalike"],
            rows,
        )
        self._auto_save(f"Meta audience for '{desc[:60]}': {len(rows)} segments")
        return (
            {"success": True, "audience": spec},
            {"type": "meta_audience_designed", "agent": self.ROLE},
        )

    def _placement_plan(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        budget = args.get("total_budget")
        if not campaign or budget is None or str(budget).strip() == "":
            return self._err("meta_placement_plan", "campaign and total_budget required")
        spec = self._llm_json_ctx(
            "Split Meta placement budget. Return JSON "
            '{"currency":"","placements":[{"placement":"","pct":0,"amount":0,'
            '"rationale":"","format_notes":""}],"testing_plan":[""]}',
            f"Campaign: {campaign}\nTotal budget: {budget}\n"
            f"Objective: {args.get('objective','')}\nAudience: {args.get('audience','')}",
            recall_query=f"Meta placement budget split {campaign}",
        )
        if not spec.get("placements"):
            return self._empty_llm("meta_placement_plan")
        rows = []
        for p in spec.get("placements") or []:
            if not isinstance(p, dict):
                continue
            rows.append([
                p.get("placement", ""),
                p.get("pct", ""),
                p.get("amount", ""),
                p.get("rationale", ""),
                p.get("format_notes", ""),
            ])
        self._publish_table(
            f"Meta placements - {campaign[:40]}",
            ["placement", "pct", "amount", "rationale", "format_notes"],
            rows,
        )
        self._auto_save(f"Meta placement plan for '{campaign[:40]}': budget={budget}, "
                        f"{len(rows)} placements")
        return (
            {"success": True, "plan": spec,
             "instruction": "Meta-only placement split - Parker owns cross-channel budget."},
            {"type": "meta_placement_planned", "campaign": campaign, "agent": self.ROLE},
        )

    def _audit_account(self, args: dict):
        ctx = (args.get("account_context") or "").strip()
        campaign = (args.get("campaign") or "").strip()
        live_parts: list[str] = []
        if self.provider_connected(self.PLATFORM):
            for camp in self._campaign_targets(campaign)[:3]:
                live_parts.append(f"{camp.get('name')}: {self._fetch_compact_metrics(camp)}")
        live = "\n".join(live_parts)
        web = self._search_context("Meta Ads pixel CAPI conversion tracking policy 2026 checklist")
        spec = self._llm_json_ctx(
            'Return JSON {"checks":[{"area":"pixel|capi|learning|policy|tracking|creative",'
            '"item":"","status":"ok|warning|critical|unknown","severity":"low|medium|high",'
            '"fix":""}],"summary":"","priority_fixes":[""]}',
            f"Context: {ctx or '(not provided)'}\nCampaign: {campaign or '(account-wide)'}\n"
            f"Live metrics: {live or '(not connected or no data)'}\nReference:\n{web}",
            max_tokens=2200,
            recall_query="Meta account audit pixel tracking issues",
        )
        if not spec.get("checks"):
            return self._empty_llm("audit_meta_account")
        rows = []
        for c in spec.get("checks") or []:
            if not isinstance(c, dict):
                continue
            rows.append([
                c.get("area", ""),
                c.get("item", ""),
                c.get("status", ""),
                c.get("severity", ""),
                c.get("fix", ""),
            ])
        self._publish_table("Meta account audit", ["area", "item", "status", "severity", "fix"], rows)
        critical = sum(1 for c in spec.get("checks", []) if isinstance(c, dict) and c.get("status") == "critical")
        self._auto_save(f"Meta audit: {len(rows)} checks, {critical} critical. "
                        f"Summary: {(spec.get('summary') or '')[:120]}")
        return (
            {"success": True, "audit": spec,
             "instruction": "Present audit checklist; fixes are recommendations - no spend changes."},
            {"type": "meta_account_audited", "agent": self.ROLE},
        )

    def _propose_scale(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("propose_meta_scale", "campaign required")
        # "Scale this ad set by 30%" is only meaningful against real performance -
        # without it the percentages are invented advice about live money.
        perf, measured = self._performance_evidence(campaign, args.get("performance") or "")
        if not measured:
            return self._needs_platform_data("propose_meta_scale", "propose scaling moves")
        spec = self._llm_json_ctx(
            'Return JSON {"moves":[{"target":"campaign|ad_set","name":"","action":"scale|hold|'
            'reduce|test","change_pct":0,"rationale":"","risk":""}],"summary":""} - every move must '
            'cite the metric that justifies it, and only at the level the data covers: if you were '
            'given campaign totals, do not quote ad-set figures you were not given. Label any '
            'industry benchmark you use as a general benchmark, never as this account\'s data.',
            f"Campaign: {campaign}\nPerformance (actual): {perf}\n"
            f"Goal: {args.get('goal','')}",
            recall_query=f"Meta scale {campaign} past performance",
        )
        if not spec.get("moves"):
            return self._empty_llm("propose_meta_scale")
        rows = []
        for m in spec.get("moves") or []:
            if not isinstance(m, dict):
                continue
            rows.append([
                m.get("target", ""),
                m.get("name", ""),
                m.get("action", ""),
                m.get("change_pct", ""),
                m.get("rationale", ""),
                m.get("risk", ""),
            ])
        self._publish_table(
            f"Meta scale proposal - {campaign[:40]}",
            ["target", "name", "action", "change_pct", "rationale", "risk"],
            rows,
        )
        self._auto_save(f"Meta scale proposal for '{campaign[:40]}': "
                        f"{', '.join(m.get('action','') for m in spec.get('moves',[]) if isinstance(m,dict))}")
        return (
            {"success": True, "proposal": spec,
             "instruction": "Recommendations only - Parker must approve any live budget increase."},
            {"type": "meta_scale_proposed", "campaign": campaign, "agent": self.ROLE},
        )

    def _creative_report(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("meta_creative_report", "campaign required")
        metrics_ctx = ""
        if self.provider_connected(self.PLATFORM):
            parts = []
            for camp in self._campaign_targets(campaign)[:5]:
                compact = self._fetch_compact_metrics(camp)
                if compact != "(no data)":
                    parts.append(f"{camp.get('name')}: {compact}")
            metrics_ctx = "\n".join(parts)
        # With ad-level data this is a performance report. Without it, asking for CTR and
        # CPA per creative produced invented figures for creatives that were themselves
        # invented - so drop to a forward-looking test plan and carry no metric columns.
        measured = bool(metrics_ctx)
        if measured:
            spec = self._llm_json_ctx(
                'Return JSON {"creatives":[{"name":"","format":"","ctr":"","cpa":"","verdict":'
                '"top|average|underperform","fatigue_risk":"low|medium|high","action":""}],'
                '"refresh_priority":[""],"summary":""} - use only the metrics given; leave a field '
                'empty rather than estimating it.',
                f"Campaign: {campaign}\nLive campaign metrics: {metrics_ctx}",
                max_tokens=2200,
                recall_query=f"Meta creatives {campaign} performance CTR CPA",
            )
        else:
            spec = self._llm_json_ctx(
                'Return JSON {"creatives":[{"name":"","format":"","hypothesis":"",'
                '"fatigue_risk":"low|medium|high","action":""}],"refresh_priority":[""],'
                '"summary":""}. No ad-level data is available, so propose creative concepts to '
                'TEST - never report performance. Give no CTR, CPA or spend figures, and open the '
                'summary by stating that no performance data exists yet.',
                f"Campaign: {campaign}\nAd-level performance data: none available",
                max_tokens=2200,
                recall_query=f"Meta creatives {campaign} test plan formats",
            )
        if not spec.get("creatives"):
            return self._empty_llm("meta_creative_report")

        headers = (["creative", "format", "ctr", "cpa", "verdict", "fatigue", "action"] if measured
                   else ["proposed_creative", "format", "hypothesis", "fatigue_risk", "action"])
        rows = []
        for c in spec.get("creatives") or []:
            if not isinstance(c, dict):
                continue
            rows.append(
                [c.get("name", ""), c.get("format", ""), c.get("ctr", ""), c.get("cpa", ""),
                 c.get("verdict", ""), c.get("fatigue_risk", ""), c.get("action", "")]
                if measured else
                [c.get("name", ""), c.get("format", ""), c.get("hypothesis", ""),
                 c.get("fatigue_risk", ""), c.get("action", "")]
            )
        self._publish_table(
            f"Meta creative {'report' if measured else 'test plan'} - {campaign[:40]}",
            headers,
            rows,
        )
        tops = [c.get("name","") for c in spec.get("creatives",[])
                if isinstance(c,dict) and c.get("verdict") == "top"]
        self._auto_save(f"Meta creative report '{campaign[:30]}': "
                        f"top={', '.join(tops[:3]) or 'none'}, "
                        f"refresh={', '.join(spec.get('refresh_priority',[])[:3])}")
        return (
            {"success": True, "report": spec, "has_performance_data": measured,
             "instruction": ("Creative-level view for Meta - Parker owns cross-channel performance "
                             "summary." if measured else
                             "This is a creative TEST PLAN, not a performance report - no ad-level "
                             "data exists yet. Say that up front and do not describe how any "
                             "creative performed.")},
            {"type": "meta_creative_reported", "campaign": campaign, "agent": self.ROLE},
        )
