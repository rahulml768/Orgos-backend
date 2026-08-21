"""Google Ads Manager (Logan) - Search, Display & PMax execution specialist."""

from __future__ import annotations

from app.agents.base import tool
from app.agents.marketing.ads_channel_base import AdsChannelAgent
from app.core.logger import get_logger
# Shared with the platform service - these tools are sync, the API client is async,
# and the agent loop may or may not already be inside a loop when it calls them.
from app.services.analytics.ads_platform_service import _run_async

log = get_logger(__name__)


class GoogleAdsManager(AdsChannelAgent):
    ROLE = "google_ads_manager"
    PLATFORM = "google_ads"
    PLATFORM_LABEL = "Google Ads"

    def _capability_families(self) -> dict:
        """Group the Google Ads tools by the JOB - build a new campaign before spend, or
        optimise a running account from real data - open the family the task needs and keep
        the rest one open_toolkit call away."""
        return {
            "BUILD": (
                "designing a new campaign before any spend - the campaign/ad-group "
                "structure, the paid-search keyword plan, and the responsive search ads",
                # launch_ads_campaign closes this family. A capability the scoper never
                # opens is a capability the agent does not have: it comes from the base,
                # belongs to no family, and was therefore filtered out of every turn -
                # so the plan came back as documents and the campaign was never queued.
                ("build_google_campaign_structure", "keyword_plan", "draft_rsa_ads",
                 "launch_ads_campaign", "enable_campaign"),
            ),
            "OPTIMIZE": (
                "improving a running account from real data - pull live metrics, audit "
                "search terms and account health, propose bid changes, and score "
                "landing-page fit against keyword intent",
                ("pull_google_insights", "search_terms_audit", "audit_google_account",
                 "propose_google_bid_adjust", "landing_page_fit", "list_campaigns",
                 "set_campaign_budget", "add_negative_keywords", "add_keywords",
                 "set_keyword_bid", "pause_keywords"),
            ),
        }

    def _extra_tools(self) -> list:
        # super() carries launch_ads_campaign - see AdsChannelAgent for why the
        # specialist, not only the director, has to be able to finish the job.
        return super()._extra_tools() + [
            tool(
                "list_campaigns",
                "What is ACTUALLY in the Google Ads account right now: every campaign with "
                "its status, type and daily budget. Read-only. Use whenever the founder asks "
                "what they have running, or before advising on an account you have not "
                "looked at - a paused campaign with a budget is invisible in spend figures "
                "and is usually the thing worth telling them about.",
                {}, [],
            ),
            tool(
                "enable_campaign",
                "Turn a PAUSED campaign on. THIS STARTS SPENDING REAL MONEY at its daily "
                "budget, so only call it when the founder has asked for that campaign by "
                "name - never to 'finish setting things up', and never on your own "
                "initiative. Campaigns are created paused deliberately; this is the step "
                "that makes one live. If more than one paused campaign matches the name it "
                "refuses and asks which, rather than guessing with their money.",
                {"campaign": {"type": "string",
                              "description": "The campaign name, as the founder said it"}},
                ["campaign"],
            ),
            tool(
                "set_campaign_budget",
                "Change what a campaign spends per day. CHANGES REAL SPEND - only when the "
                "founder named the campaign and the number. Reports the old figure beside "
                "the new one, because the size of the change is the point.",
                {"campaign": {"type": "string"}, "daily_budget": {"type": "string"}},
                ["campaign", "daily_budget"],
            ),
            tool(
                "add_negative_keywords",
                "Stop a campaign matching queries it should not. The one post-launch change "
                "that only REDUCES spend, so it is the first thing to reach for after a "
                "search-terms audit finds money going somewhere useless. Added at campaign "
                "level as PHRASE negatives, so they also block queries containing them.",
                {"campaign": {"type": "string"},
                 "terms": {"type": "array", "items": {"type": "string"},
                           "description": "The queries to block - real ones, from the audit"}},
                ["campaign", "terms"],
            ),
            tool(
                "add_keywords",
                "Add keywords to a live campaign's ad group. This WIDENS what it matches, "
                "so it can only increase spend - name them explicitly, never a guess at "
                "what might work. Refuses if the campaign has more than one ad group rather "
                "than picking, since keywords in the wrong group compete with the wrong ads.",
                {"campaign": {"type": "string"},
                 "keywords": {"type": "array", "items": {"type": "string"}},
                 "match_type": {"type": "string", "enum": ["EXACT", "PHRASE", "BROAD"]}},
                ["campaign", "keywords"],
            ),
            tool(
                "set_keyword_bid",
                "Set what ONE keyword pays per click - the apply half of "
                "propose_google_bid_adjust. CHANGES REAL SPEND. Name the keyword and the "
                "bid exactly; reports the old figure beside the new one.",
                {"campaign": {"type": "string"}, "keyword": {"type": "string"},
                 "bid": {"type": "string", "description": "Max CPC, e.g. 1.50"}},
                ["campaign", "keyword", "bid"],
            ),
            tool(
                "pause_keywords",
                "Stop bidding on keywords that are losing money, WITHOUT deleting them - "
                "their history survives and they can be turned back on. Use after a "
                "search-terms audit or a bid review names the ones not paying for "
                "themselves. Reports any that were already off rather than staying silent.",
                {"campaign": {"type": "string"},
                 "keywords": {"type": "array", "items": {"type": "string"}}},
                ["campaign", "keywords"],
            ),
            tool(
                "pull_google_insights",
                "Pull LIVE Google Ads metrics: spend, conversions, CPA, ROAS, CTR, clicks, "
                "impressions. Exports performance CSV/xlsx. Optional campaign name filter.",
                {"campaign": {"type": "string"}},
                [],
            ),
            tool(
                "build_google_campaign_structure",
                "Blueprint Google Ads: Search/PMax/Display - campaigns, ad groups, match types. "
                "No spend. Exports structure table.",
                {
                    "objective": {"type": "string"},
                    "campaign_type": {
                        "type": "string",
                        "enum": ["search", "performance_max", "display"],
                    },
                    "budget": {"type": "string", "description": "Budget amount as text"},
                    "geo": {"type": "string"},
                },
                ["objective"],
            ),
            tool(
                "keyword_plan",
                "Paid search keyword plan: clusters, match types, negatives starter list. "
                "Exports keywords.csv/xlsx.",
                {
                    "product_or_offer": {"type": "string"},
                    "geo": {"type": "string"},
                    "intent": {"type": "string", "description": "e.g. high-intent demo bookings"},
                },
                ["product_or_offer"],
            ),
            tool(
                "draft_rsa_ads",
                "Draft Responsive Search Ads: up to 15 headlines, 4 descriptions, path fields. "
                "Exports rsa.csv/xlsx.",
                {
                    "campaign": {"type": "string"},
                    "landing_angle": {"type": "string"},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                },
                ["campaign", "landing_angle"],
            ),
            tool(
                "search_terms_audit",
                "Audit search terms for wasted spend: irrelevant queries, low-intent terms, "
                "negative keyword candidates. Exports terms + negatives CSV.",
                {
                    "campaign": {"type": "string"},
                    "search_terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Paste terms from Google Ads report if available",
                    },
                    "product": {"type": "string"},
                },
                ["campaign"],
            ),
            tool(
                "audit_google_account",
                "Google Ads health audit: conversion tracking, quality score signals, bidding "
                "strategy fit, impression share gaps. Exports audit CSV. No spend changes.",
                {
                    "account_context": {"type": "string"},
                    "campaign": {"type": "string"},
                },
                [],
            ),
            tool(
                "propose_google_bid_adjust",
                "Recommend keyword/ad-group bid or budget adjustments on Google. "
                "Recommendation only - Parker approves live spend changes.",
                {
                    "campaign": {"type": "string"},
                    "performance": {"type": "string"},
                    "goal": {"type": "string"},
                },
                ["campaign"],
            ),
            tool(
                "landing_page_fit",
                "Score landing page fit vs keyword intent: message match, CTA, trust, speed hints. "
                "Uses web fetch on URL. Exports fit matrix CSV.",
                {
                    "landing_url": {"type": "string"},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                    "offer": {"type": "string"},
                },
                ["landing_url", "keywords"],
            ),
        ]

    # ── the account as it actually is ─────────────────────────────────────────
    #
    # Both of these go straight to the Google Ads API rather than to a model. That is the
    # whole point: what campaigns exist and whether one is running are FACTS about the
    # founder's account, and a plausible answer to either is worse than no answer.

    def _list_campaigns(self) -> tuple[dict, dict]:
        blocked = self._require_connected()
        if blocked:
            return blocked
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService
        out = _run_async(GoogleAdsApiService().list_campaigns(self.company_id))
        if not out.get("success"):
            return ({"error": out.get("error")},
                    {"type": "error", "tool": "list_campaigns",
                     "message": str(out.get("error"))[:200]})
        return (out, {"type": "campaigns_listed", "platform": self.PLATFORM,
                      "total": out.get("total"), "enabled": out.get("enabled")})

    #: The three post-launch changes, and what each one does to spend. Held together
    #: because they share one shape - name the campaign, refuse ambiguity, report what
    #: actually changed - and differ only in direction.
    _CHANGES = {
        "set_campaign_budget":   ("budget_changed",   ("campaign", "daily_budget")),
        "add_negative_keywords": ("negatives_added",  ("campaign", "terms")),
        "add_keywords":          ("keywords_added",   ("campaign", "keywords", "match_type")),
        "set_keyword_bid":       ("bid_changed",      ("campaign", "keyword", "bid")),
        "pause_keywords":        ("keywords_paused",  ("campaign", "keywords")),
    }

    def _account_change(self, name: str, args: dict) -> tuple[dict, dict]:
        """Apply a change to a campaign that already exists.

        These were the gap that made the whole channel read-only after launch: the account
        could be built and measured, and then not touched. A recommendation the founder has
        to go and apply by hand is half a job - and the half that is missing is the one
        that costs them money while they get to it.
        """
        blocked = self._require_connected()
        if blocked:
            return blocked
        action, fields = self._CHANGES[name]
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService

        svc = GoogleAdsApiService()
        kwargs = {k: args.get(k) for k in fields if args.get(k) is not None}
        if not kwargs.get("campaign"):
            return ({"error": "name the campaign - I will not change one by guessing"},
                    {"type": "error", "tool": name, "message": "no campaign named"})
        call = {"set_campaign_budget": svc.set_campaign_budget,
                "add_negative_keywords": svc.add_negative_keywords,
                "add_keywords": svc.add_keywords,
                "set_keyword_bid": svc.set_keyword_bid,
                "pause_keywords": svc.pause_keywords}[name]
        out = _run_async(call(self.company_id, **kwargs))

        if not out.get("success"):
            if out.get("ambiguous"):
                return ({**out, "instruction": "Change NOTHING. List what matched and ask "
                                               "which they meant."},
                        {"type": "needs_clarification",
                         "question": out.get("error")})
            return ({"error": out.get("error")},
                    {"type": "error", "tool": name, "message": str(out.get("error"))[:200]})
        return (out, {"type": action, "platform": self.PLATFORM,
                      "campaign": out.get("campaign")})

    def _enable_campaign(self, args: dict) -> tuple[dict, dict]:
        blocked = self._require_connected()
        if blocked:
            return blocked
        name = (args.get("campaign") or "").strip()
        if not name:
            return ({"error": "name the campaign - I will not enable one by guessing"},
                    {"type": "error", "tool": "enable_campaign", "message": "no campaign named"})
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService
        out = _run_async(GoogleAdsApiService().enable_campaign(self.company_id, name))
        if not out.get("success"):
            # Ambiguity comes back as a question to put to the founder, not an error to
            # apologise for - two campaigns matching one name is something only they can
            # settle, and settling it wrongly spends their money on the wrong thing.
            if out.get("ambiguous"):
                return ({**out, "instruction":
                         "Do NOT enable anything. List the matches with their daily budgets "
                         "and ask which one they meant."},
                        {"type": "needs_clarification",
                         "question": f"Which campaign did you mean? {len(out.get('matches') or [])} "
                                     f"paused ones match '{name}'."})
            return ({"error": out.get("error")},
                    {"type": "error", "tool": "enable_campaign",
                     "message": str(out.get("error"))[:200]})
        return (out, {"type": "campaign_enabled", "platform": self.PLATFORM,
                      "campaign": out.get("campaign"),
                      "daily_budget": out.get("daily_budget")})

    def _execute_extra(self, name: str, args: dict):
        shared = super()._execute_extra(name, args)
        if shared is not None:
            return shared
        if name == "list_campaigns":
            return self._list_campaigns()
        if name in ("set_campaign_budget", "add_negative_keywords", "add_keywords",
                    "set_keyword_bid", "pause_keywords"):
            return self._account_change(name, args)
        if name == "enable_campaign":
            return self._enable_campaign(args)
        if name == "pull_google_insights":
            return self._pull_platform_insights(args, tool_name="google_insights_pulled")
        if name == "build_google_campaign_structure":
            return self._build_structure(args)
        if name == "keyword_plan":
            return self._keyword_plan(args)
        if name == "draft_rsa_ads":
            return self._draft_rsa(args)
        if name == "search_terms_audit":
            return self._search_terms_audit(args)
        if name == "audit_google_account":
            return self._audit_account(args)
        if name == "propose_google_bid_adjust":
            return self._propose_bid_adjust(args)
        if name == "landing_page_fit":
            return self._landing_page_fit(args)
        return None

    # ── Tool handlers ─────────────────────────────────────────────────────────

    def _build_structure(self, args: dict):
        objective = (args.get("objective") or "").strip()
        if not objective:
            return self._err("build_google_campaign_structure", "objective required")
        ctype = args.get("campaign_type") or "search"
        spec = self._llm_json_ctx(
            "Design Google Ads structure. Return JSON: "
            '{"campaigns":[{"name":"","type":"","budget":"","bidding":"","geo":""}],'
            '"ad_groups":[{"campaign":"","name":"","theme":"","match_types":[]}],"notes":[""]}',
            f"Objective: {objective}\nType: {ctype}\nBudget: {args.get('budget','')}\n"
            f"Geo: {args.get('geo','')}",
            recall_query=f"Google Ads structure {ctype} {objective}",
        )
        if not spec.get("ad_groups"):
            return self._empty_llm("build_google_campaign_structure")
        rows = []
        for ag in spec.get("ad_groups") or []:
            if not isinstance(ag, dict):
                continue
            rows.append([
                ag.get("campaign", ""),
                ag.get("name", ""),
                ag.get("theme", ""),
                ", ".join(ag.get("match_types") or []),
            ])
        self._publish_table(
            f"Google structure - {objective[:50]}",
            ["campaign", "ad_group", "theme", "match_types"],
            rows,
        )
        self._auto_save(f"Google {ctype} structure for '{objective[:50]}': "
                        f"{len(rows)} ad groups")
        return (
            {"success": True, "structure": spec,
             "instruction": "Hand to Parker for launch approval - do not claim live."},
            {"type": "google_structure_built", "agent": self.ROLE},
        )

    def _keyword_plan(self, args: dict):
        offer = (args.get("product_or_offer") or "").strip()
        if not offer:
            return self._err("keyword_plan", "product_or_offer required")
        spec = self._llm_json_ctx(
            'Return JSON {"keywords":[{"keyword":"","match_type":"exact|phrase|broad",'
            '"tier":"high|medium|low","notes":""}],"negatives":[""]}',
            f"Offer: {offer}\nGeo: {args.get('geo','')}\nIntent: {args.get('intent','')}",
            recall_query=f"keyword plan {offer} search intent negatives",
        )
        if not spec.get("keywords"):
            return self._empty_llm("keyword_plan")
        rows = []
        for kw in spec.get("keywords") or []:
            if not isinstance(kw, dict):
                continue
            rows.append([
                kw.get("keyword", ""),
                kw.get("match_type", ""),
                kw.get("tier", ""),
                kw.get("notes", ""),
            ])
        self._publish_table(
            f"Keyword plan - {offer[:40]}",
            ["keyword", "match_type", "tier", "notes"],
            rows,
        )
        negatives = spec.get("negatives") or []
        if negatives:
            self._publish_table(
                "Negative keywords starter",
                ["negative"],
                [[n] for n in negatives if n],
            )
        self._auto_save(f"Keyword plan for '{offer[:40]}': {len(rows)} keywords, "
                        f"{len(negatives)} negatives")
        return (
            {"success": True, "plan": spec},
            {"type": "keyword_plan_built", "agent": self.ROLE},
        )

    def _draft_rsa(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        angle = (args.get("landing_angle") or "").strip()
        if not campaign or not angle:
            return self._err("draft_rsa_ads", "campaign and landing_angle required")
        kws = ", ".join(args.get("keywords") or [])
        spec = self._llm_json_ctx(
            'Return JSON {"headlines":[""],"descriptions":[""],"path1":"","path2":"",'
            '"pinning_notes":""} - up to 15 headlines, 4 descriptions.',
            f"Campaign: {campaign}\nAngle: {angle}\nKeywords: {kws}",
            max_tokens=2200,
            recall_query=f"RSA ads {campaign} headlines brand voice",
        )
        if not spec.get("headlines"):
            return self._empty_llm("draft_rsa_ads")
        h_rows = [[i + 1, h] for i, h in enumerate(spec.get("headlines") or []) if h]
        d_rows = [[i + 1, d] for i, d in enumerate(spec.get("descriptions") or []) if d]
        self._publish_table(f"RSA headlines - {campaign[:30]}", ["#", "headline"], h_rows)
        self._publish_table(f"RSA descriptions - {campaign[:30]}", ["#", "description"], d_rows)
        self._auto_save(f"RSA for '{campaign[:30]}': {len(h_rows)} headlines, "
                        f"{len(d_rows)} descriptions, angle='{angle[:40]}'")
        return (
            {"success": True, "rsa": spec,
             "instruction": "Present headlines/descriptions; files exported for upload review."},
            {"type": "rsa_drafted", "campaign": campaign, "agent": self.ROLE},
        )

    def _search_terms_audit(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("search_terms_audit", "campaign required")
        terms = args.get("search_terms") or []
        # ASK THE ACCOUNT BEFORE ASKING THE FOUNDER. The refusal below - no terms, so no
        # numbers - was the right answer to having no data, and it quietly became the
        # normal outcome: the data was in the account the whole time and nothing fetched
        # it, so a founder with API access was pasting search terms out of the Google Ads
        # UI to get an audit of an account we can read directly.
        if not terms:
            try:
                from app.services.analytics.google_ads_api_service import GoogleAdsApiService
                pulled = _run_async(GoogleAdsApiService().search_terms(
                    self.company_id, campaign_name=campaign))
                if pulled.get("success") and pulled.get("terms"):
                    # Real figures travel WITH each term, so the audit reasons over cost
                    # instead of guessing which query was expensive.
                    terms = [f"{t['term']} — {t['clicks']} clicks, ${t['cost']}, "
                             f"{t['conversions']} conv" for t in pulled["terms"]]
                    log.info(f"search_terms_audit: pulled {len(terms)} real terms for '{campaign}'")
            except Exception as e:
                log.warning(f"search-term pull failed, auditing without figures: {e}")
        # Auditing terms nobody has seen means inventing both the queries AND their
        # clicks and cost - a fabricated spend report. With no real terms, this becomes
        # an honest pre-launch negatives plan instead, with no numeric columns at all.
        if terms:
            spec = self._llm_json_ctx(
                'Return JSON {"terms":[{"term":"","clicks":"","cost":"","intent":"high|medium|low|waste",'
                '"verdict":"keep|watch|negative","reason":""}],"negatives":[""],"summary":""} - audit '
                'ONLY the terms given. Leave clicks and cost empty unless those figures appear in the '
                'pasted data; never estimate them.',
                f"Campaign: {campaign}\nProduct: {args.get('product','')}\n"
                f"Search terms:\n" + "\n".join(f"- {t}" for t in terms[:200]),
                max_tokens=2200,
                recall_query=f"search terms {campaign} negative keywords wasted spend",
            )
        else:
            spec = self._llm_json_ctx(
                'Return JSON {"terms":[{"term":"","intent":"high|medium|low|waste",'
                '"verdict":"keep|watch|negative","reason":""}],"negatives":[""],"summary":""}. '
                'No search-term report was provided, so these are ANTICIPATED query patterns for '
                'this product, not observed ones - say so in the summary and give no click, cost '
                'or spend figures.',
                f"Campaign: {campaign}\nProduct: {args.get('product','')}\n"
                f"No search-term report available - plan negatives ahead of spend.",
                max_tokens=2200,
                recall_query=f"search terms {campaign} negative keywords wasted spend",
            )
        if not spec.get("terms") and not spec.get("negatives"):
            return self._empty_llm("search_terms_audit")

        observed = bool(terms)
        headers = (["term", "clicks", "cost", "intent", "verdict", "reason"] if observed
                   else ["anticipated_term", "intent", "verdict", "reason"])
        rows = []
        for t in spec.get("terms") or []:
            if not isinstance(t, dict):
                continue
            rows.append(
                [t.get("term", ""), t.get("clicks", ""), t.get("cost", ""),
                 t.get("intent", ""), t.get("verdict", ""), t.get("reason", "")]
                if observed else
                [t.get("term", ""), t.get("intent", ""), t.get("verdict", ""), t.get("reason", "")]
            )
        self._publish_table(
            f"Search terms {'audit' if observed else 'plan (pre-launch)'} - {campaign[:40]}",
            headers,
            rows,
        )
        negatives = spec.get("negatives") or []
        if negatives:
            self._publish_table(
                "Suggested negatives",
                ["negative"],
                [[n] for n in negatives if n],
            )
        waste = sum(1 for t in spec.get("terms",[]) if isinstance(t,dict) and t.get("verdict") == "negative")
        self._auto_save(f"Search terms audit '{campaign[:30]}': {len(rows)} terms, "
                        f"{waste} waste/negative, {len(negatives)} negatives suggested")
        return (
            {"success": True, "audit": spec, "observed_data": observed,
             "instruction": ("Export negatives for upload." if observed else
                             "These are ANTICIPATED query patterns, not a real search-terms report - "
                             "say that explicitly, and ask for the Google Ads search-terms export (or "
                             "connect Google Ads) to audit actual wasted spend.")},
            {"type": "search_terms_audited", "campaign": campaign, "agent": self.ROLE},
        )

    def _audit_account(self, args: dict):
        ctx = (args.get("account_context") or "").strip()
        campaign = (args.get("campaign") or "").strip()
        live_parts: list[str] = []
        if self.provider_connected(self.PLATFORM):
            for camp in self._campaign_targets(campaign)[:3]:
                live_parts.append(f"{camp.get('name')}: {self._fetch_compact_metrics(camp)}")
        live = "\n".join(live_parts)
        web = self._search_context(
            "Google Ads conversion tracking quality score bidding best practices 2026")
        spec = self._llm_json_ctx(
            'Return JSON {"checks":[{"area":"tracking|bidding|quality|structure|negatives|pmax",'
            '"item":"","status":"ok|warning|critical|unknown","severity":"low|medium|high",'
            '"fix":""}],"summary":"","priority_fixes":[""]}',
            f"Context: {ctx or '(not provided)'}\nCampaign: {campaign or '(account-wide)'}\n"
            f"Live metrics: {live or '(not connected or no data)'}\nReference:\n{web}",
            max_tokens=2200,
            recall_query="Google Ads account audit tracking quality issues",
        )
        if not spec.get("checks"):
            return self._empty_llm("audit_google_account")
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
        self._publish_table("Google Ads account audit",
                            ["area", "item", "status", "severity", "fix"], rows)
        critical = sum(1 for c in spec.get("checks",[])
                       if isinstance(c,dict) and c.get("status") == "critical")
        self._auto_save(f"Google audit: {len(rows)} checks, {critical} critical. "
                        f"Summary: {(spec.get('summary') or '')[:120]}")
        return (
            {"success": True, "audit": spec,
             "instruction": "Account health checklist - recommendations only, no live bid changes."},
            {"type": "google_account_audited", "agent": self.ROLE},
        )

    def _propose_bid_adjust(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("propose_google_bid_adjust", "campaign required")
        # A bid proposal is nothing but numbers - current bid, proposed bid, change %.
        # Without real account data every one of them would be fiction.
        perf, measured = self._performance_evidence(campaign, args.get("performance") or "")
        if not measured:
            return self._needs_platform_data("propose_google_bid_adjust", "propose bid changes")
        spec = self._llm_json_ctx(
            'Return JSON {"adjustments":[{"level":"campaign|ad_group|keyword","name":"",'
            '"current_bid":"","proposed_bid":"","change_pct":0,"rationale":"","risk":""}],'
            '"summary":""} - every adjustment must cite the metric that justifies it, and only at '
            'the level the data covers: if you were given campaign totals, do not quote ad-group or '
            'keyword figures you were not given. Label any industry benchmark you use as a general '
            'benchmark, never as this account\'s data.',
            f"Campaign: {campaign}\nPerformance (actual): {perf}\n"
            f"Goal: {args.get('goal','')}",
            recall_query=f"Google bid adjust {campaign} CPA ROAS",
        )
        if not spec.get("adjustments"):
            return self._empty_llm("propose_google_bid_adjust")
        rows = []
        for a in spec.get("adjustments") or []:
            if not isinstance(a, dict):
                continue
            rows.append([
                a.get("level", ""),
                a.get("name", ""),
                a.get("current_bid", ""),
                a.get("proposed_bid", ""),
                a.get("change_pct", ""),
                a.get("rationale", ""),
                a.get("risk", ""),
            ])
        self._publish_table(
            f"Google bid proposal - {campaign[:40]}",
            ["level", "name", "current", "proposed", "change_pct", "rationale", "risk"],
            rows,
        )
        self._auto_save(f"Google bid proposal '{campaign[:30]}': "
                        f"{len(rows)} adjustments proposed")
        return (
            {"success": True, "proposal": spec,
             "instruction": "Bid recommendations only - Parker must approve live spend/bid changes."},
            {"type": "google_bid_proposed", "campaign": campaign, "agent": self.ROLE},
        )

    def _landing_page_fit(self, args: dict):
        url = (args.get("landing_url") or "").strip()
        keywords = args.get("keywords") or []
        if not url or not keywords:
            return self._err("landing_page_fit", "landing_url and keywords required")
        web = self._search_context(f"site:{url} {args.get('offer','')}")
        if not web:
            web = self._search_context(url)
        spec = self._llm_json_ctx(
            'Return JSON {"scores":[{"keyword":"","message_match":0,"cta_match":0,"trust":0,'
            '"overall":0,"gaps":[""],"fixes":[""]}],"page_summary":"","top_issues":[""]} '
            "Scores 0-10.",
            f"URL: {url}\nOffer: {args.get('offer','')}\nKeywords: {', '.join(keywords)}\n"
            f"Web context:\n{web or '(limited - score from URL + keywords only)'}",
            max_tokens=2200,
            recall_query=f"landing page {url} keyword intent match",
        )
        if not spec.get("scores"):
            return self._empty_llm("landing_page_fit")
        rows = []
        for s in spec.get("scores") or []:
            if not isinstance(s, dict):
                continue
            rows.append([
                s.get("keyword", ""),
                s.get("message_match", ""),
                s.get("cta_match", ""),
                s.get("trust", ""),
                s.get("overall", ""),
                "; ".join(s.get("gaps") or []),
                "; ".join(s.get("fixes") or []),
            ])
        self._publish_table(
            f"LP fit - {url[:50]}",
            ["keyword", "message", "cta", "trust", "overall", "gaps", "fixes"],
            rows,
        )
        avg = sum(s.get("overall",0) for s in spec.get("scores",[]) if isinstance(s,dict)) / max(len(spec.get("scores",[])),1)
        self._auto_save(f"LP fit score for {url[:40]}: avg={avg:.1f}/10, "
                        f"issues={', '.join(spec.get('top_issues',[])[:3])}")
        return (
            {"success": True, "fit": spec,
             "instruction": "Intent vs landing page alignment - hand LP fixes to content/Blake if needed."},
            {"type": "landing_page_fit_scored", "url": url, "agent": self.ROLE},
        )
