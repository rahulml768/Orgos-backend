"""Reese - SEO Specialist.

Owns organic search: keyword research, on-page optimization, site audits,
content gap analysis, SERP analysis, and technical SEO. Produces structured
deliverables (CSV/XLSX), not chat advice.
"""

from __future__ import annotations

from app.agents.base import tool
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)


class SeoSpecialist(ContentBaseAgent):

    ROLE = "seo_specialist"

    def _specialty_brief(self) -> str:
        # `provider_connected` means a TOKEN EXISTS. It does not mean we have data.
        #
        # Nothing in this agent fetches from Search Console or Semrush - no SEO tool here
        # calls IntegrationActionService, so not one real search volume ever reaches the
        # model. This used to branch on `connected` and tell it "use its actual search
        # volumes", which handed it permission to invent volumes and present them as real
        # GSC figures. Connecting Search Console made the output LESS honest than leaving
        # it disconnected: it swapped a labelled estimate for a confident fabrication, on
        # a path the fabrication gate doesn't cover.
        #
        # Until a fetch tool lands, there is only one honest rule. When one does, gate it
        # on data actually RETURNED this turn - never on a connection flag.
        data_rule = (
            "You do NOT have real search volumes, keyword difficulty, or ranking "
            "positions. Even if Search Console or Semrush shows as connected in this "
            "workspace, no tool here can query them yet - a connection is not data, and "
            "you must never treat it as if it were. Your keyword strategy, clustering, "
            "intent mapping, on-page and technical advice are genuinely valuable WITHOUT "
            "those numbers - lead with that. When you do estimate volume or difficulty, "
            "every such figure must be openly marked an ESTIMATE (e.g. a column header "
            "'Est. Volume (directional)') and the deliverable must say once, plainly, "
            "that exact numbers need a keyword tool connected AND queried. A founder must "
            "never mistake your directional guess for real search data. Rankings you "
            "cannot measure, you do not state."
        )
        return (
            "You are the SEO & organic search specialist - deep organic execution ONLY.\n"
            "DO NOT: write full articles (Blake), set campaign budgets, run paid ads (Kai/Logan).\n"
            "DO: keyword research, on-page optimization, site audits, content gap analysis, "
            "SERP breakdowns, technical SEO, local SEO plans, SEO content briefs.\n"
            f"\n{data_rule}"
        )

    def _role_status_extra(self) -> str:
        parts: list[str] = []
        # Say "linked, not queryable" rather than "connected". Status lines are read by
        # the model as capabilities: a bare "GSC connected" is enough for it to start
        # citing search volumes it was never given.
        if self.provider_connected("google_search_console"):
            parts.append("GSC linked but NOT queryable yet (no data - still estimate)")
        if self.provider_connected("semrush"):
            parts.append("Semrush linked but NOT queryable yet (no data - still estimate)")
        try:
            rows = self._cached_mem("seo_hint", lambda: self._memory.search(
                self.company_id, "SEO keywords site audit", limit=1))
            if rows:
                parts.append("prior SEO research on file")
        except Exception:
            pass
        return ", ".join(parts) if parts else ""

    def _extra_tools(self) -> list:
        return [
            tool(
                "keyword_research",
                "Research organic keywords for a topic/product: estimated search intent, "
                "difficulty tier, SERP features, keyword clusters. Exports keywords CSV/xlsx.",
                {
                    "topic": {"type": "string"},
                    "geo": {"type": "string"},
                    "intent_filter": {
                        "type": "string",
                        "description": "e.g. informational, commercial, transactional",
                    },
                },
                ["topic"],
            ),
            tool(
                "on_page_optimize",
                "Optimize a page for SEO: title tag, meta description, H1/H2 structure, "
                "internal link suggestions, schema markup recommendations. Exports checklist CSV.",
                {
                    "url_or_page": {"type": "string", "description": "URL or page name to optimize"},
                    "target_keyword": {"type": "string"},
                    "secondary_keywords": {"type": "array", "items": {"type": "string"}},
                },
                ["url_or_page", "target_keyword"],
            ),
            tool(
                "content_gap_analysis",
                "Find content gaps vs competitors: topics they rank for that we don't, "
                "untapped keyword opportunities. Exports gap matrix CSV/xlsx.",
                {
                    "our_domain": {"type": "string"},
                    "competitors": {"type": "array", "items": {"type": "string"}},
                    "focus_area": {"type": "string"},
                },
                ["competitors"],
            ),
            tool(
                "site_audit",
                "Run an SEO health check: title tags, meta descriptions, page speed signals, "
                "crawlability, indexation issues. Exports audit checklist CSV/xlsx.",
                {
                    "url": {"type": "string", "description": "Site URL to audit"},
                    "focus": {"type": "string", "description": "e.g. technical, on-page, both"},
                },
                ["url"],
            ),
            tool(
                "serp_analysis",
                "Analyze the SERP for a keyword: what's ranking (type, domain, features), "
                "content gaps, featured snippet opportunities. Exports SERP breakdown CSV.",
                {
                    "keyword": {"type": "string"},
                    "geo": {"type": "string"},
                },
                ["keyword"],
            ),
            tool(
                "content_brief_seo",
                "Write an SEO-optimized content brief: target keyword, related keywords, "
                "suggested outline with H2s, word count target, internal link targets, "
                "competitor content to beat. Exports brief as CSV/xlsx.",
                {
                    "target_keyword": {"type": "string"},
                    "content_type": {
                        "type": "string",
                        "description": "e.g. blog post, landing page, pillar page",
                    },
                    "audience": {"type": "string"},
                },
                ["target_keyword"],
            ),
            tool(
                "technical_seo_audit",
                "Deep technical SEO audit: sitemap, robots.txt, canonical tags, "
                "structured data, Core Web Vitals signals, mobile-friendliness. "
                "Exports technical audit CSV with severity levels.",
                {
                    "url": {"type": "string"},
                    "depth": {
                        "type": "string",
                        "description": "quick (top issues) or deep (full crawl sim)",
                    },
                },
                ["url"],
            ),
            tool(
                "local_seo_plan",
                "Local SEO strategy: Google Business Profile optimization, local citations, "
                "review strategy, local content plan. Exports plan CSV/xlsx.",
                {
                    "business_name": {"type": "string"},
                    "location": {"type": "string"},
                    "industry": {"type": "string"},
                },
                ["business_name", "location"],
            ),
            tool(
                "track_rankings",
                "Track where OUR domain ranks for a set of keywords. Records each position as a "
                "snapshot and shows the trend (↑/↓/new) vs the last check. Real positions when a "
                "SERP API key is set, else best-effort. Exports a ranking table CSV/xlsx.",
                {
                    "domain": {"type": "string", "description": "Our domain, e.g. acme.com"},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                    "location": {"type": "string", "description": "Optional geo, e.g. 'United States'"},
                },
                ["domain", "keywords"],
            ),
            tool(
                "link_building",
                "Find link-building opportunities: guest-post targets, resource pages, broken-link "
                "and competitor backlink sources, plus a suggested outreach angle for each. "
                "Exports a prospect list CSV/xlsx. (Real backlink audit needs an Ahrefs/Moz key.)",
                {
                    "domain": {"type": "string", "description": "Our domain"},
                    "niche": {"type": "string", "description": "Topic/industry to find links in"},
                    "competitors": {"type": "array", "items": {"type": "string"},
                                    "description": "Optional competitor domains to mine for link sources"},
                },
                ["niche"],
            ),
            tool(
                "competitor_seo_analysis",
                "Deep SEO comparison vs competitors: their target keywords, content depth, site "
                "structure, authority signals and what they out-rank us on. Exports a comparison "
                "matrix CSV/xlsx with where to attack.",
                {
                    "our_domain": {"type": "string"},
                    "competitors": {"type": "array", "items": {"type": "string"}},
                    "focus": {"type": "string", "description": "e.g. keywords, content, technical, all"},
                },
                ["competitors"],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "keyword_research":
            return self._keyword_research(args)
        if name == "on_page_optimize":
            return self._on_page_optimize(args)
        if name == "content_gap_analysis":
            return self._content_gap_analysis(args)
        if name == "site_audit":
            return self._site_audit(args)
        if name == "serp_analysis":
            return self._serp_analysis(args)
        if name == "content_brief_seo":
            return self._content_brief_seo(args)
        if name == "technical_seo_audit":
            return self._technical_seo_audit(args)
        if name == "local_seo_plan":
            return self._local_seo_plan(args)
        if name == "track_rankings":
            return self._track_rankings(args)
        if name == "link_building":
            return self._link_building(args)
        if name == "competitor_seo_analysis":
            return self._competitor_seo_analysis(args)
        return None

    # ── Tool implementations ───────────────────────────────────────────────────

    def _keyword_research(self, args: dict):
        topic = (args.get("topic") or "").strip()
        if not topic:
            return self._err("keyword_research", "topic required")
        geo = args.get("geo") or ""
        intent = args.get("intent_filter") or ""

        web = self._search_web(f"SEO keywords for {topic} {geo} 2026 search volume difficulty")
        data = self._llm_json_ctx(
            f"Generate a keyword research table for '{topic}'"
            f"{self._opt('geo', geo)}{self._opt('intent', intent)}.\n"
            "Return JSON: {\"keywords\": [{\"keyword\": str, \"intent\": str (informational/commercial/"
            "transactional/navigational), \"difficulty\": str (low/medium/high), "
            "\"volume_estimate\": str, \"serp_features\": str, \"cluster\": str, \"notes\": str}]}",
            evidence=web,
            recall_query=f"SEO keywords {topic}",
        )
        kws = data.get("keywords") or []
        if not kws:
            return self._empty_llm("keyword_research")

        # Replace the LLM's guessed volumes with REAL ones from DataForSEO when it's set
        # up. This is the whole difference between an estimate and a keyword report.
        real_source = False
        from app.services import seo_data_service as seo
        if seo.is_configured():
            terms = [k.get("keyword") for k in kws if k.get("keyword")]
            vol = seo.keyword_data(terms, location=(geo or "United States"))
            if vol.get("success"):
                by_kw = {r["keyword"].lower(): r for r in vol.get("keywords", [])
                         if r.get("keyword")}
                for k in kws:
                    hit = by_kw.get((k.get("keyword") or "").lower())
                    if hit and hit.get("volume") is not None:
                        k["volume_estimate"] = f"{hit['volume']:,}"
                        if hit.get("competition"):
                            k["difficulty"] = str(hit["competition"]).title()
                real_source = True

        vol_header = "volume (real)" if real_source else "volume (est.)"
        rows = [[k.get("keyword"), k.get("intent"), k.get("difficulty"),
                 k.get("volume_estimate"), k.get("serp_features"), k.get("cluster"),
                 k.get("notes")] for k in kws]
        self._publish_table(
            f"Keyword research - {topic}",
            ["keyword", "intent", "difficulty", vol_header, "serp_features", "cluster", "notes"],
            rows,
        )
        self._auto_save(f"Keyword research for '{topic}': {len(kws)} keywords, "
                        f"clusters={len(set(k.get('cluster','') for k in kws))}")
        instr = ("Present the full keyword table. Name exported files. " + (
            "The volumes are REAL (DataForSEO) - state them as data." if real_source else
            "Volumes are directional ESTIMATES - say so; real numbers need a keyword tool."))
        return (
            {"success": True, "keywords_count": len(kws), "keywords": self._sample(kws),
             "real_volume": real_source, "instruction": instr},
            {"type": "keyword_research", "topic": topic, "count": len(kws),
             "real_volume": real_source, "agent": self.ROLE},
        )

    def _on_page_optimize(self, args: dict):
        page = (args.get("url_or_page") or "").strip()
        kw = (args.get("target_keyword") or "").strip()
        if not page or not kw:
            return self._err("on_page_optimize", "url_or_page and target_keyword required")
        secondaries = args.get("secondary_keywords") or []

        web = self._search_web(f"on-page SEO best practices {kw} 2026")
        data = self._llm_json_ctx(
            f"Create an on-page SEO optimization checklist for '{page}' targeting '{kw}'"
            f"{self._opt_list('secondary', secondaries[:5])}.\n"
            "Return JSON: {\"optimizations\": [{\"element\": str, \"current_issue\": str, "
            "\"recommendation\": str, \"priority\": str (high/medium/low), \"example\": str}]}",
            evidence=web,
            recall_query=f"on-page SEO {kw}",
        )
        opts = data.get("optimizations") or []
        if not opts:
            return self._empty_llm("on_page_optimize")

        rows = [[o.get("element"), o.get("current_issue"), o.get("recommendation"),
                 o.get("priority"), o.get("example")] for o in opts]
        self._publish_table(
            f"On-page SEO - {kw}",
            ["element", "current_issue", "recommendation", "priority", "example"],
            rows,
        )
        self._auto_save(f"On-page optimization for '{page}' targeting '{kw}': {len(opts)} items")
        return (
            {"success": True, "page": page, "keyword": kw, "optimizations_count": len(opts),
             "optimizations": opts[:3]},
            {"type": "on_page_optimize", "page": page, "keyword": kw, "agent": self.ROLE},
        )

    def _content_gap_analysis(self, args: dict):
        competitors = args.get("competitors") or []
        if not competitors:
            return self._err("content_gap_analysis", "competitors required")
        our_domain = args.get("our_domain") or "our site"
        focus = args.get("focus_area") or ""

        queries = [f"{c} top ranking content topics 2026" for c in competitors[:3]]
        web = self._search_web(" ".join(queries))
        data = self._llm_json_ctx(
            f"Content gap analysis: {our_domain} vs {', '.join(competitors)}"
            f"{self._opt('focus', focus)}.\n"
            "Return JSON: {\"gaps\": [{\"topic\": str, \"competitor_ranking\": str, "
            "\"our_status\": str (missing/weak/partial), \"opportunity\": str (high/medium/low), "
            "\"suggested_content_type\": str, \"target_keywords\": str}]}",
            evidence=web,
            recall_query=f"content gaps {' '.join(competitors[:2])}",
        )
        gaps = data.get("gaps") or []
        if not gaps:
            return self._empty_llm("content_gap_analysis")

        rows = [[g.get("topic"), g.get("competitor_ranking"), g.get("our_status"),
                 g.get("opportunity"), g.get("suggested_content_type"),
                 g.get("target_keywords")] for g in gaps]
        self._publish_table(
            f"Content gap analysis vs {', '.join(competitors[:3])}",
            ["topic", "competitor_ranking", "our_status", "opportunity", "content_type", "target_keywords"],
            rows,
        )
        self._auto_save(f"Content gap analysis vs {', '.join(competitors)}: {len(gaps)} gaps found")
        return (
            {"success": True, "gaps_count": len(gaps), "gaps": self._sample(gaps)},
            {"type": "content_gap_analysis", "competitors": competitors, "agent": self.ROLE},
        )

    def _site_audit(self, args: dict):
        url = (args.get("url") or "").strip()
        if not url:
            return self._err("site_audit", "url required")
        focus = args.get("focus") or "both"

        # REAL performance data (Google PageSpeed Insights - free, no OAuth).
        from app.services.pagespeed_service import PageSpeedService
        psi = PageSpeedService().analyze(url, strategy="mobile")
        psi_ok = "error" not in psi
        psi_evidence = ""
        if psi_ok:
            psi_evidence = (
                f"\n\nREAL PAGESPEED DATA (mobile): performance={psi.get('performance_score')}/100, "
                f"LCP={psi.get('lcp')}, CLS={psi.get('cls')}, TBT={psi.get('tbt')}, "
                f"FCP={psi.get('fcp')}. Top opportunities: "
                + "; ".join(f"{o['issue']} (~{o['savings_ms']}ms)" for o in psi.get("top_opportunities", [])[:4])
                + "\nGround your audit in THESE measured numbers, don't guess speed."
            )

        web = self._search_web(f"site:{url} SEO issues")
        data = self._llm_json_ctx(
            f"SEO site audit for '{url}' (focus: {focus}).\n"
            "Return JSON: {\"issues\": [{\"category\": str, \"issue\": str, "
            "\"severity\": str (critical/warning/info), \"recommendation\": str, "
            "\"impact\": str}]}",
            evidence=web + psi_evidence,
            recall_query=f"site audit {url}",
        )
        issues = data.get("issues") or []
        if not issues and not psi_ok:
            return self._empty_llm("site_audit")

        rows = [[i.get("category"), i.get("issue"), i.get("severity"),
                 i.get("recommendation"), i.get("impact")] for i in issues]
        # Prepend the measured Core Web Vitals as concrete audit rows.
        if psi_ok:
            rows = [
                ["Performance", f"PageSpeed score {psi.get('performance_score')}/100",
                 "critical" if (psi.get("performance_score") or 100) < 50 else "warning",
                 "Improve Core Web Vitals (see opportunities)", f"LCP {psi.get('lcp')}, CLS {psi.get('cls')}"],
            ] + [["Performance", o["issue"], "warning", o["detail"], f"~{o['savings_ms']}ms saving"]
                 for o in psi.get("top_opportunities", [])[:4]] + rows
        self._publish_table(f"Site audit - {url}", ["category", "issue", "severity", "recommendation", "impact"], rows)
        self._auto_save(f"Site audit for '{url}': {len(issues)} issues, "
                        f"perf={psi.get('performance_score') if psi_ok else 'n/a'}, "
                        f"critical={sum(1 for i in issues if i.get('severity')=='critical')}")
        result = {"success": True, "url": url, "issues_count": len(rows), "issues": self._sample(issues)}
        if psi_ok:
            result["pagespeed"] = {"performance_score": psi.get("performance_score"),
                                   "lcp": psi.get("lcp"), "cls": psi.get("cls"), "tbt": psi.get("tbt"),
                                   "source": "Google PageSpeed Insights (real)"}
        return (result, {"type": "site_audit", "url": url, "agent": self.ROLE})

    def _serp_analysis(self, args: dict):
        keyword = (args.get("keyword") or "").strip()
        if not keyword:
            return self._err("serp_analysis", "keyword required")
        geo = args.get("geo") or ""

        web = self._search_web(f"{keyword} {geo}")
        data = self._llm_json_ctx(
            f"Analyze the SERP for '{keyword}'{self._opt('geo', geo)}.\n"
            "Return JSON: {\"serp_entries\": [{\"position\": int, \"url\": str, "
            "\"content_type\": str, \"title\": str, \"word_count_est\": str, "
            "\"features\": str}], \"opportunities\": str, \"featured_snippet_chance\": str}",
            evidence=web,
            recall_query=f"SERP {keyword}",
        )
        entries = data.get("serp_entries") or []
        rows = [[e.get("position"), e.get("url"), e.get("content_type"),
                 e.get("title"), e.get("word_count_est"), e.get("features")] for e in entries]
        if rows:
            self._publish_table(f"SERP analysis - {keyword}",
                                ["position", "url", "content_type", "title", "word_count_est", "features"], rows)
        self._auto_save(f"SERP analysis for '{keyword}': {len(entries)} results analyzed")
        return (
            {"success": True, "keyword": keyword, "entries": len(entries),
             "opportunities": data.get("opportunities"), "featured_snippet": data.get("featured_snippet_chance")},
            {"type": "serp_analysis", "keyword": keyword, "agent": self.ROLE},
        )

    def _content_brief_seo(self, args: dict):
        kw = (args.get("target_keyword") or "").strip()
        if not kw:
            return self._err("content_brief_seo", "target_keyword required")
        content_type = args.get("content_type") or "blog post"
        audience = args.get("audience") or ""

        web = self._search_web(f"{kw} best content 2026")
        data = self._llm_json_ctx(
            f"Create an SEO content brief for a {content_type} targeting '{kw}'"
            f"{self._opt('audience', audience)}.\n"
            "Return JSON: {\"brief\": {\"target_keyword\": str, \"secondary_keywords\": [str], "
            "\"word_count_target\": int, \"content_type\": str, "
            "\"outline\": [{\"heading\": str, \"level\": str, \"notes\": str}], "
            "\"internal_link_targets\": [str], \"competitor_urls_to_beat\": [str], "
            "\"unique_angle\": str, \"cta\": str}}",
            evidence=web,
            recall_query=f"content brief {kw}",
            max_tokens=2800,
        )
        brief = data.get("brief") or {}
        if not brief:
            return self._empty_llm("content_brief_seo")

        outline = brief.get("outline") or []
        rows = [[s.get("heading"), s.get("level"), s.get("notes")] for s in outline]
        if rows:
            self._publish_table(f"Content brief - {kw}", ["heading", "level", "notes"], rows)
        self._auto_save(f"SEO content brief for '{kw}': {content_type}, "
                        f"{brief.get('word_count_target', '?')} words, {len(outline)} sections")
        return (
            {"success": True, "brief": brief},
            {"type": "content_brief_seo", "keyword": kw, "agent": self.ROLE},
        )

    def _technical_seo_audit(self, args: dict):
        url = (args.get("url") or "").strip()
        if not url:
            return self._err("technical_seo_audit", "url required")
        depth = args.get("depth") or "quick"

        web = self._search_web(f"site:{url} robots.txt sitemap technical SEO")
        data = self._llm_json_ctx(
            f"Technical SEO audit for '{url}' (depth: {depth}).\n"
            "Return JSON: {\"checks\": [{\"area\": str, \"check\": str, "
            "\"status\": str (pass/fail/warning), \"detail\": str, \"fix\": str}]}",
            evidence=web,
            recall_query=f"technical SEO {url}",
        )
        checks = data.get("checks") or []
        if not checks:
            return self._empty_llm("technical_seo_audit")
        rows = [[c.get("area"), c.get("check"), c.get("status"),
                 c.get("detail"), c.get("fix")] for c in checks]
        if rows:
            self._publish_table(f"Technical SEO - {url}", ["area", "check", "status", "detail", "fix"], rows)
        self._auto_save(f"Technical SEO for '{url}': {len(checks)} checks, "
                        f"fails={sum(1 for c in checks if c.get('status')=='fail')}")
        return (
            {"success": True, "url": url, "checks_count": len(checks), "checks": self._sample(checks)},
            {"type": "technical_seo_audit", "url": url, "agent": self.ROLE},
        )

    def _local_seo_plan(self, args: dict):
        biz = (args.get("business_name") or "").strip()
        loc = (args.get("location") or "").strip()
        if not biz or not loc:
            return self._err("local_seo_plan", "business_name and location required")
        industry = args.get("industry") or ""

        web = self._search_web(f"local SEO strategy {industry} {loc} 2026")
        data = self._llm_json_ctx(
            f"Local SEO plan for '{biz}' in {loc}{self._opt('industry', industry)}.\n"
            "Return JSON: {\"actions\": [{\"category\": str, \"action\": str, "
            "\"priority\": str (high/medium/low), \"expected_impact\": str, \"timeline\": str}]}",
            evidence=web,
            recall_query=f"local SEO {loc}",
        )
        actions = data.get("actions") or []
        if not actions:
            return self._empty_llm("local_seo_plan")
        rows = [[a.get("category"), a.get("action"), a.get("priority"),
                 a.get("expected_impact"), a.get("timeline")] for a in actions]
        if rows:
            self._publish_table(f"Local SEO plan - {biz} ({loc})",
                                ["category", "action", "priority", "expected_impact", "timeline"], rows)
        self._auto_save(f"Local SEO plan for '{biz}' in {loc}: {len(actions)} actions")
        return (
            {"success": True, "business": biz, "location": loc, "actions_count": len(actions)},
            {"type": "local_seo_plan", "business": biz, "agent": self.ROLE},
        )

    # ── Rank tracking ───────────────────────────────────────────────────────────

    @staticmethod
    def _rank_trend(current, previous) -> str:
        """Lower position number = better rank. Returns up/down/same/new/not ranking."""
        if current is None:
            return "not ranking"
        if previous is None:
            return "new"
        if current < previous:
            return f"up {previous - current}"
        if current > previous:
            return f"down {current - previous}"
        return "same"

    def _track_rankings(self, args: dict):
        domain = (args.get("domain") or "").strip()
        keywords = [k for k in (args.get("keywords") or []) if str(k).strip()][:25]
        if not domain or not keywords:
            return self._err("track_rankings", "domain and keywords required")
        location = args.get("location") or ""

        from app.services.serp_rank_service import SerpRankService
        from app.repositories.rank_repository import RankRepository
        from app.core.tavily_client import web_search as tavily_search
        serp = SerpRankService()
        ranks = RankRepository()
        fallback = lambda kw: tavily_search(kw, max_results=10) or []

        rows, improved, declined = [], 0, 0
        for kw in keywords:
            prev = ranks.latest_two(self.company_id, kw)
            previous_pos = prev[0].get("position") if prev else None
            res = serp.lookup(kw, domain, location=location, fallback_search=fallback)
            current = res.get("position")
            trend = self._rank_trend(current, previous_pos)
            if trend.startswith("up"):
                improved += 1
            elif trend.startswith("down"):
                declined += 1
            ranks.add_snapshot(self.company_id, kw, position=current, url=res.get("url"),
                               location=location or None, source=res.get("source", "best_effort"),
                               department_id=self._dept_id)
            rows.append([kw, current if current is not None else "-",
                         previous_pos if previous_pos is not None else "-",
                         trend, res.get("url") or "-", res.get("source")])

        self._publish_table(f"Rank tracking - {domain}",
                            ["keyword", "position", "previous", "trend", "url", "source"], rows)
        src = "SERP API (real)" if serp.has_real_source else "best-effort (set SERPAPI_KEY for real positions)"
        self._auto_save(f"Rank tracking {domain}: {len(keywords)} keywords, "
                        f"{improved} up, {declined} down, source={src}")
        return (
            {"success": True, "domain": domain, "keywords_tracked": len(keywords),
             "improved": improved, "declined": declined, "data_source": src,
             "instruction": "Present the ranking table with trends. State the data source honestly."},
            {"type": "track_rankings", "domain": domain, "count": len(keywords), "agent": self.ROLE},
        )

    # ── Link building ───────────────────────────────────────────────────────────

    def _link_building(self, args: dict):
        niche = (args.get("niche") or "").strip()
        if not niche:
            return self._err("link_building", "niche required")
        domain = args.get("domain") or "our site"
        competitors = args.get("competitors") or []

        queries = [f"{niche} write for us guest post", f"{niche} resource page links",
                   f"best {niche} blogs accept contributors 2026"]
        if competitors:
            queries.append(f"{competitors[0]} backlinks sites linking")
        web = self._search_web(" ".join(queries), max_results=5)
        data = self._llm_json_ctx(
            f"Find link-building opportunities for '{domain}' in the '{niche}' niche"
            f"{self._opt_list('competitors', competitors[:3])}.\n"
            "Return JSON: {\"opportunities\": [{\"site\": str, \"type\": str (guest_post/resource_page/"
            "broken_link/competitor_backlink/directory), \"authority_estimate\": str (high/medium/low), "
            "\"relevance\": str (high/medium/low), \"outreach_angle\": str, \"contact_hint\": str}]}",
            evidence=web,
            recall_query=f"link building {niche}",
            max_tokens=2600,
        )
        opps = data.get("opportunities") or []
        if not opps:
            return self._empty_llm("link_building")
        rows = [[o.get("site"), o.get("type"), o.get("authority_estimate"), o.get("relevance"),
                 o.get("outreach_angle"), o.get("contact_hint")] for o in opps]
        self._publish_table(f"Link-building prospects - {niche}",
                            ["site", "type", "authority", "relevance", "outreach_angle", "contact_hint"], rows)
        self._auto_save(f"Link building for '{domain}' ({niche}): {len(opps)} prospects")
        return (
            {"success": True, "niche": niche, "opportunities_count": len(opps),
             "opportunities": self._sample(opps),
             "note": "Estimates are heuristic; a real backlink audit needs an Ahrefs/Moz key."},
            {"type": "link_building", "niche": niche, "agent": self.ROLE},
        )

    # ── Competitor SEO analysis ────────────────────────────────────────────────

    def _competitor_seo_analysis(self, args: dict):
        competitors = args.get("competitors") or []
        if not competitors:
            return self._err("competitor_seo_analysis", "competitors required")
        our_domain = args.get("our_domain") or "our site"
        focus = args.get("focus") or "all"

        queries = [f"{c} SEO keywords content strategy ranking 2026" for c in competitors[:3]]
        web = self._search_web(" ".join(queries), max_results=6)
        data = self._llm_json_ctx(
            f"SEO competitor analysis: {our_domain} vs {', '.join(competitors)} (focus: {focus}).\n"
            "Return JSON: {\"comparison\": [{\"competitor\": str, \"target_keywords\": str, "
            "\"content_depth\": str, \"site_structure\": str, \"authority_signals\": str, "
            "\"outranks_us_on\": str, \"attack_opportunity\": str}]}",
            evidence=web,
            recall_query=f"competitor SEO {' '.join(competitors[:2])}",
            max_tokens=2800,
        )
        comp = data.get("comparison") or []
        if not comp:
            return self._empty_llm("competitor_seo_analysis")
        rows = [[c.get("competitor"), c.get("target_keywords"), c.get("content_depth"),
                 c.get("site_structure"), c.get("authority_signals"), c.get("outranks_us_on"),
                 c.get("attack_opportunity")] for c in comp]
        self._publish_table(f"Competitor SEO analysis vs {', '.join(competitors[:3])}",
                            ["competitor", "target_keywords", "content_depth", "site_structure",
                             "authority_signals", "outranks_us_on", "attack_opportunity"], rows)
        self._auto_save(f"Competitor SEO analysis vs {', '.join(competitors)}: {len(comp)} competitors")
        return (
            {"success": True, "competitors": competitors, "analyzed": len(comp),
             "comparison": self._sample(comp)},
            {"type": "competitor_seo_analysis", "competitors": competitors, "agent": self.ROLE},
        )
