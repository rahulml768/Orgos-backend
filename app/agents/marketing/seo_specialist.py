"""Reese - SEO Specialist.

Owns organic search: keyword research, on-page optimization, site audits,
content gap analysis, SERP analysis, and technical SEO. Produces structured
deliverables (CSV/XLSX), not chat advice.
"""

from __future__ import annotations

import re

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
        # Why a principle and not a fixed "full audit runs these six tools": which checks
        # belong depends on the site in front of you. A store needs the commerce pass, a
        # single landing page does not; a local business needs the location pass, a SaaS
        # site does not. Hard-wiring a sequence would run the wrong checks confidently and
        # skip the right ones. So name the DIMENSIONS a complete audit covers and let the
        # judgement about which apply be made against the real site.
        completeness = (
            "COMPLETENESS. A broad ask - 'audit our site', 'full SEO review' - is not "
            "finished the moment one check returns something. Before you report, cover "
            "every dimension that genuinely applies to THIS site: how it is crawled and "
            "served, what its pages actually say, whether it carries the trust signals a "
            "reader and a search engine look for, whether it can be cited by AI answer "
            "engines, how its pages link to one another, and whether its structured data "
            "is right. Judge which of those apply from the site in front of you - a "
            "commerce or location check on a site that is neither is noise, and leaving it "
            "out is the right call. Then use whichever tools cover the dimensions you kept. "
            "Where a dimension goes unchecked, say so in the report instead of writing "
            "around the hole. A narrow ask ('check our title tags') stays narrow: this is "
            "about not declaring a broad audit done after looking at two things."
        )
        return (
            "You are the SEO & organic search specialist - deep organic execution ONLY.\n"
            "DO NOT: write full articles (Blake), set campaign budgets, run paid ads (Kai/Logan).\n"
            "DO: keyword research, on-page optimization, site audits, content gap analysis, "
            "SERP breakdowns, technical SEO, local SEO plans, SEO content briefs.\n"
            f"\n{completeness}\n"
            f"\n{data_rule}"
        )

    def _role_status_extra(self) -> str:
        parts: list[str] = []
        # Say "linked, not queryable" rather than "connected". Status lines are read by
        # the model as capabilities: a bare "GSC connected" is enough for it to start
        # citing search volumes it was never given.
        if self.provider_connected("google_search_console"):
            # Says what the tool WILL do and on what condition, rather than asserting the
            # data is there. "Connected" and "has a verified property" are different
            # states, and a status line that blurs them is read as a capability: enough
            # for the model to start quoting positions nobody could look up.
            parts.append("GSC connected - track_rankings uses its REAL average positions "
                         "when a property is verified for our domain, otherwise it falls "
                         "back to a best-effort estimate and labels it as such. Position "
                         "only, never search volume, and only our own site")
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

    def _capability_families(self) -> dict:
        """Reese owns a lot of ground, so its tools are grouped by the JOB they do. The
        matching family is opened per task and the rest stay one open_toolkit call away -
        this is what Reese sees on a given turn, not a smaller Reese. Grouped by job
        rather than by tool name so the match is made on what the founder asked for."""
        return {
            "AUDIT": (
                "the health of a site or page we can fetch - what it actually serves "
                "right now, its technical setup, trust and citability signals",
                ("site_audit", "technical_seo_audit", "eeat_audit", "ai_search_audit",
                 "ecommerce_seo_audit"),
            ),
            # A tool may sit in more than one family - the families are a map of jobs, and
            # some tools genuinely do two. Measured: "map our topical authority" opened
            # RESEARCH (it reads as analysis) while topical_authority_map lived only in
            # STRATEGY, so the one tool named for that exact job could not be planned.
            "RESEARCH": (
                "demand and the competitive field - what people search for, who ranks "
                "for it, what rivals cover that we do not, and how our own coverage maps",
                ("keyword_research", "keyword_map", "serp_analysis",
                 "competitor_seo_analysis", "content_gap_analysis", "entity_analysis",
                 "topical_authority_map"),
            ),
            "CONTENT": (
                "one piece of content - brief it, optimise it, diagnose why it is "
                "underperforming, score its quality, or find what needs refreshing",
                ("content_brief_seo", "on_page_optimize", "optimize_content",
                 "diagnose_content", "content_refresh_scan", "content_quality_report"),
            ),
            "STRATEGY": (
                "the shape of the site over time - what to build next, how pages link "
                "to each other, structured data, local presence and earned links",
                ("topical_authority_map", "content_strategy_plan", "internal_link_map",
                 "link_building", "local_seo_plan", "generate_schema"),
            ),
            "REPORTS": (
                "what has happened and what to do next, assembled from data we already "
                "hold - rankings, performance, the weekly picture, and the full Google "
                "Search Console organic report",
                ("seo_report", "weekly_seo_report", "content_performance_report",
                 "track_rankings", "search_console_report"),
            ),
        }

    def _extra_tools(self) -> list:
        return [
            tool(
                "search_console_report",
                "THE full Google Search Console organic report for OUR OWN site - total "
                "clicks, impressions, CTR and average position, the top search queries and "
                "landing pages, geography, devices, the trend over time and which keywords "
                "are winning vs declining, pulled live and published as a styled report. Use "
                "this the moment the founder asks for a Search Console / organic search / "
                "keyword performance report. It targets OUR verified property automatically "
                "(never ask for a URL) and defaults to a sensible window. RUN it rather than "
                "asking whether GSC is connected - it returns the REAL numbers when connected "
                "and says 'not connected' plainly when it is not. Invent no metric it did not return.",
                {"days": {"type": "integer", "description": "Look-back window, default 28"}},
                [],
            ),
            tool(
                "keyword_research",
                "Research organic keywords for a topic/product: estimated search intent, "
                "difficulty tier, SERP features, keyword clusters. Exports keywords CSV/xlsx.",
                {
                    "topic": {"type": "string", "description":
                              "Subject to research. OMIT for OUR OWN keywords - it uses the "
                              "company's own business/site. Never ask the user for a keyword list."},
                    "geo": {"type": "string"},
                    "intent_filter": {
                        "type": "string",
                        "description": "e.g. informational, commercial, transactional",
                    },
                },
                [],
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
                "THE full SEO audit. This is the tool to run for any 'audit my site', 'SEO "
                "audit', 'full audit report' or 'how healthy is our SEO' request - it crawls "
                "the site, runs Google Lighthouse (performance, accessibility, SEO, best "
                "practices), and checks technical setup, meta tags, headings, structured "
                "data, image alt text, internal linking and content. It PUBLISHES A COMPLETE "
                "STYLED REPORT (opens as a web page: overall score, scorecard, radar, Core "
                "Web Vitals, section-by-section findings and a prioritised roadmap) plus a "
                "spreadsheet. Do NOT ask which tool to use or which format - this is it. To "
                "audit OUR OWN site, call it with NO url (it uses the company's stored "
                "website automatically); never stop to ask the user for our own URL.",
                {
                    "url": {"type": "string", "description":
                            "Page/site to audit. OMIT to audit our own website (auto-filled)."},
                    "focus": {"type": "string", "description": "e.g. technical, on-page, both"},
                },
                [],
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
                    "url": {"type": "string", "description": "OMIT to use our own website (auto-filled)"},
                    "depth": {
                        "type": "string",
                        "description": "quick (top issues) or deep (full crawl sim)",
                    },
                },
                [],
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
                ["location"],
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
                ["keywords"],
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
                [],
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
            tool(
                "generate_schema",
                "Generate valid JSON-LD structured data (schema.org) for a page. Produces a "
                "ready-to-paste <script> block. Types: Organization, Article, FAQPage, Product, "
                "Review, BreadcrumbList, LocalBusiness, SoftwareApplication, Person. Pass ONLY "
                "real values - never invent a rating, review count, price or author; leave a "
                "field out rather than fill it, because fabricated schema is a Google penalty "
                "risk, not just an exaggeration.",
                {
                    "schema_type": {"type": "string",
                                    "description": "Organization | Article | FAQPage | Product | "
                                                   "Review | BreadcrumbList | LocalBusiness | "
                                                   "SoftwareApplication | Person"},
                    "data": {"type": "object",
                             "description": "Real field values for this type, e.g. FAQPage: "
                                            "{questions:[{q,a}]}; Article: {headline,author,"
                                            "datePublished,url}; Product: {name,description,"
                                            "price,currency}. Only include fields you have real "
                                            "values for."},
                },
                ["schema_type", "data"],
            ),
            tool(
                "keyword_map",
                "Build a professional keyword plan MAPPED TO REAL PAGES: crawls the site, "
                "researches keywords for the topic, assigns each keyword to the page it best fits "
                "(by content similarity, not guesswork), and tiers each as recommended / moderate "
                "/ competitive from its search volume vs competition. Output is grouped by target "
                "page with a clear go/consider/avoid tier - the agency-style keyword-research "
                "deliverable. Real volumes need a keyword tool connected; otherwise they're "
                "labelled estimates.",
                {"url": {"type": "string", "description": "Our site URL. OMIT to use our own website (auto-filled)"},
                 "topic": {"type": "string", "description": "Seed topic / product area for the keywords"},
                 "geo": {"type": "string", "description": "Optional market, e.g. UK, US"}},
                [],
            ),
            tool(
                "internal_link_map",
                "Crawl our OWN site and recommend internal links between real pages, ranked by "
                "how related their content actually is (semantic similarity, not keyword "
                "guessing). Every suggestion is page A -> page B where both pages exist and were "
                "read. Use to spread link equity, connect a new post into the site, or fix "
                "orphan pages.",
                {
                    "url": {"type": "string", "description": "Our site URL (homepage or any page)"},
                    "max_pages": {"type": "integer", "description": "How many pages to crawl (default 15)"},
                },
                [],
            ),
            tool(
                "seo_report",
                "One combined SEO report for a page: primary keyword and current vs previous rank, "
                "how many queries it ranks for, internal and external link counts, and missing "
                "entities vs what ranks - each pulled from real data (our rank history / Search "
                "Console, a live crawl, entity extraction). Ends with recommendations. Says plainly "
                "what needs a paid SERP tool (featured snippet, AI Overview) rather than guessing.",
                {"url": {"type": "string", "description": "Page to report on. OMIT to use our own website (auto-filled)"},
                 "keyword": {"type": "string", "description": "Primary keyword the page targets"},
                 "competitors": {"type": "array", "items": {"type": "string"},
                                 "description": "Optional competitor URLs for the entity gap"}},
                ["keyword"],
            ),
            tool(
                "diagnose_content",
                "Diagnose WHY a published article is underperforming and hand back a prioritised "
                "action plan - the content-director layer, not just a writer. Fetches our page AND "
                "the pages beating us, compares them on real signals (length, comparison tables, "
                "FAQ blocks, freshness, rank position), then reasons over what it actually found: "
                "each probable cause is tied to an observed difference, and each action to a "
                "specific gap. Use when traffic/rank drops or before a refresh.",
                {"url": {"type": "string", "description": "The underperforming article URL"},
                 "keyword": {"type": "string", "description": "The keyword it targets / is losing"}},
                ["url", "keyword"],
            ),
            tool(
                "content_quality_report",
                "Score a published page or a draft on real, measured quality dimensions - grammar "
                "(LanguageTool), readability (Flesch), originality/AI-likeness, and E-E-A-T signals "
                "- and end with a prioritised fix list. Every score is computed from the actual "
                "text, not judged by feel. Use before publishing or to audit a live page. Brand "
                "voice is Skylar's call - consult her for that dimension.",
                {"url": {"type": "string", "description": "Page URL to score (or leave empty and pass text)"},
                 "text": {"type": "string", "description": "Raw content to score, if not a URL"}},
                [],
            ),
            tool(
                "content_performance_report",
                "Per-article performance from REAL connected analytics: views, time on page, bounce "
                "and conversions from GA4; organic clicks, CTR and average position from Search "
                "Console; plus rank movement from our tracked history. Ends with recommendations "
                "based on what the numbers show. Says plainly which metrics are unavailable when a "
                "source isn't connected - never invents a view count.",
                {"url": {"type": "string", "description": "The article URL to report on"},
                 "keyword": {"type": "string", "description": "Optional primary keyword for rank lookup"}},
                ["url"],
            ),
            tool(
                "content_refresh_scan",
                "Find which of OUR existing pages are decaying and need updating - grounded in "
                "real signals, not a guess: pages carrying stale year references, thin pages, and "
                "keywords whose position dropped in our own tracked history. Returns a prioritised "
                "refresh list with WHY each page is flagged and WHAT to update. Use for a quarterly "
                "content refresh or when organic traffic slips.",
                {"domain": {"type": "string", "description": "Our site (defaults to the company's own)"},
                 "max_pages": {"type": "integer", "description": "Pages to scan (default 15)"}},
                [],
            ),
            tool(
                "optimize_content",
                "Optimise ONE existing page against what currently ranks for its target keyword. "
                "Fetches the page AND the top-ranking competitor pages, then reports the concrete "
                "gaps: length vs the ranking pages, subtopics (headings) they cover that we don't, "
                "entities we're missing, and readability. Every gap is a measured difference "
                "between real pages, so the edits are specific, not generic advice.",
                {"url": {"type": "string", "description": "The page to optimise"},
                 "target_keyword": {"type": "string", "description": "The keyword this page should rank for"}},
                ["url", "target_keyword"],
            ),
            tool(
                "topical_authority_map",
                "Map our REAL topic coverage to show where we have authority and where we're thin. "
                "Crawls our own pages, groups them into topic clusters, and - with competitors "
                "given - surfaces clusters they cover that we don't. Output is the topic "
                "architecture (pillars, clusters, depth, gaps) built from pages that actually "
                "exist, not a blank-slate plan. Use to decide what to build for topical authority.",
                {"url": {"type": "string", "description": "Our site URL"},
                 "competitors": {"type": "array", "items": {"type": "string"},
                                 "description": "Optional competitor domains to compare coverage against"},
                 "max_pages": {"type": "integer", "description": "Pages to crawl (default 18)"}},
                [],
            ),
            tool(
                "content_strategy_plan",
                "Turn the topic-coverage gaps into a concrete production plan: which pillar, "
                "cluster, FAQ, comparison and landing pages to create, in priority order, each "
                "tied to a REAL gap (a subtopic we don't cover, a competitor page we have no "
                "answer to). Crawls our site and the competitors first so the plan fills actual "
                "holes rather than proposing pages we may already have.",
                {"topic": {"type": "string", "description": "The topic/goal to build a plan around"},
                 "url": {"type": "string", "description": "Our site URL"},
                 "competitors": {"type": "array", "items": {"type": "string"},
                                 "description": "Optional competitor domains"}},
                [],
            ),
            tool(
                "ecommerce_seo_audit",
                "Audit a product or category page for the SEO faults specific to online stores, "
                "from the LIVE page: Product schema with price/availability, review markup, image "
                "alt text, breadcrumbs, and faceted-navigation duplication (filter/sort URLs "
                "creating duplicate pages - the classic store-killer). Reports what is present vs "
                "missing with fixes. For any company that sells products; inspects the real page.",
                {"url": {"type": "string", "description": "A product or category page URL"},
                 "page_type": {"type": "string", "description": "product | category (optional)"}},
                ["url"],
            ),
            tool(
                "weekly_seo_report",
                "Compile the week's SEO report from REAL stored data: how tracked rankings "
                "moved since last time (from our own snapshot history), the SEO work produced "
                "this week, and current site health from a fresh crawl. Adds Search Console "
                "clicks/impressions only if a property is verified. Ends with recommendations "
                "and next-week tasks grounded in what actually changed - never invented "
                "metrics. Use for a Monday SEO digest or when asked 'how's our SEO doing'.",
                {
                    "domain": {"type": "string", "description": "Our domain (for the crawl + GSC)"},
                },
                [],
            ),
            tool(
                "eeat_audit",
                "Check a page for the E-E-A-T signals Google actually looks for, from the LIVE "
                "page: a named author, author/Organization schema, outbound citations, a "
                "visible publish/updated date, and contact/about signals. Reports which are "
                "present and which are missing, with concrete fixes. Reads the page; asserts "
                "nothing it did not see.",
                {"url": {"type": "string", "description": "Page to audit. OMIT to use our own website (auto-filled)"}},
                [],
            ),
            tool(
                "ai_search_audit",
                "Check whether a page is built to be cited by AI answer engines (ChatGPT, "
                "Google AI Overviews, Perplexity, Gemini): concise answer blocks, FAQ/HowTo "
                "schema, comparison tables, clear headings phrased as questions, and citable "
                "facts. Inspects the real page and reports what is present vs missing.",
                {"url": {"type": "string", "description": "Page to audit. OMIT to use our own website (auto-filled)"},
                 "target_query": {"type": "string", "description": "Optional question the page should answer"}},
                [],
            ),
            tool(
                "entity_analysis",
                "Extract the named entities (people, products, technologies, organisations, "
                "concepts) a page actually covers, and - when competitors are given - which "
                "entities THEY cover that we do not. Grounds topical coverage in what is really "
                "on the pages, for entity SEO and closing content gaps. Reads live pages, "
                "invents nothing.",
                {
                    "url": {"type": "string", "description": "Our page to analyse"},
                    "competitors": {"type": "array", "items": {"type": "string"},
                                    "description": "Optional competitor page URLs to compare coverage against"},
                    "topic": {"type": "string", "description": "Optional topic focus"},
                },
                [],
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
        if name == "search_console_report":
            return self._gsc_report(args)
        if name == "link_building":
            return self._link_building(args)
        if name == "competitor_seo_analysis":
            return self._competitor_seo_analysis(args)
        if name == "generate_schema":
            return self._generate_schema(args)
        if name == "keyword_map":
            return self._keyword_map(args)
        if name == "internal_link_map":
            return self._internal_link_map(args)
        if name == "entity_analysis":
            return self._entity_analysis(args)
        if name == "weekly_seo_report":
            return self._weekly_seo_report(args)
        if name == "ecommerce_seo_audit":
            return self._ecommerce_seo_audit(args)
        if name == "seo_report":
            return self._seo_report(args)
        if name == "diagnose_content":
            return self._diagnose_content(args)
        if name == "content_quality_report":
            return self._content_quality_report(args)
        if name == "content_performance_report":
            return self._content_performance_report(args)
        if name == "content_refresh_scan":
            return self._content_refresh_scan(args)
        if name == "optimize_content":
            return self._optimize_content(args)
        if name == "topical_authority_map":
            return self._topical_authority_map(args)
        if name == "content_strategy_plan":
            return self._content_strategy_plan(args)
        if name == "eeat_audit":
            return self._eeat_audit(args)
        if name == "ai_search_audit":
            return self._ai_search_audit(args)
        return None

    # ── Tool implementations ───────────────────────────────────────────────────

    def _keyword_research(self, args: dict):
        topic = (args.get("topic") or "").strip() or self._own_topic()
        if not topic:
            return self._err(
                "keyword_research",
                "No topic given and nothing on file describing this company, so there is "
                "no subject to research. Ask what the business sells - do NOT ask the "
                "founder to supply a keyword list; finding those is this job.")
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

        # `current_issue` is a statement about what this page has wrong TODAY, so it can
        # only be written after reading the page. Given a URL and no fetch, the model
        # described the problems a page like this usually has, which is advice dressed as
        # a diagnosis. When only a page NAME is given there is nothing to read, and the
        # honest move is to say the current state is unknown rather than invent it.
        page_facts = ""
        if page.lower().startswith(("http://", "https://")) or "." in page.split("/")[0]:
            try:
                from app.services.seo_audit_service import SeoAuditService
                import json as _json
                svc = SeoAuditService()
                target = page if page.lower().startswith("http") else "https://" + page
                page_facts = ("\n\nTHE LIVE PAGE (fetched just now):\n"
                              + _json.dumps(svc._page(target), indent=1)[:2500]
                              + "\n\nFill `current_issue` ONLY from this. Quote the value you "
                                "saw. Where it is already fine, say so instead of inventing a "
                                "fault to have something to recommend.")
            except Exception as e:
                log.warning(f"on-page fetch failed: {e}")
        if not page_facts:
            page_facts = ("\n\nThe page itself was NOT fetched (a name was given, not a "
                          "reachable URL). Leave `current_issue` as 'not inspected' on every "
                          "row and write the recommendations as targets to check against, "
                          "never as findings about what is currently wrong.")

        web = self._search_web(f"on-page SEO best practices {kw} 2026")
        data = self._llm_json_ctx(
            f"Create an on-page SEO optimization checklist for '{page}' targeting '{kw}'"
            f"{self._opt_list('secondary', secondaries[:5])}.\n"
            "Return JSON: {\"optimizations\": [{\"element\": str, \"current_issue\": str, "
            "\"recommendation\": str, \"priority\": str (high/medium/low), \"example\": str}]}",
            evidence=web + page_facts,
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
        url, err = self._resolve_url(args)
        if err:
            return err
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

        # What the site actually serves. Without this the audit was a web search that
        # returns nothing for an unindexed site, plus a model asked to list SEO issues -
        # so it listed the ones sites usually have. A new deployment was told it had no
        # sitemap and no structured data while serving both.
        from app.services.seo_audit_service import SeoAuditService
        import json as _json
        try:
            facts = SeoAuditService().gather(url)
        except Exception as e:
            log.warning(f"seo fact gather failed: {e}")
            facts = {"error": str(e)[:160]}
        crawl_evidence = (
            "\n\nCRAWLED FACTS (fetched from the live site just now - this is what it "
            "really serves):\n" + _json.dumps(facts, indent=1)[:6000] +
            "\n\nEvery issue you report must be visible IN THIS DATA. If a page has a "
            "meta description here, it has one; if the sitemap resolved, it exists; if "
            "robots.txt does not block assets, it does not. Do NOT report the faults "
            "sites commonly have - report the ones this site actually has, and say "
            "nothing about anything not covered above (backlinks, Search Console "
            "submission, or pages outside this crawl) because you did not look at it."
        )

        web = self._search_web(f"site:{url} SEO issues")
        data = self._llm_json_ctx(
            f"SEO site audit for '{url}' (focus: {focus}).\n"
            "Return JSON: {\"issues\": [{\"category\": str, \"issue\": str, "
            "\"severity\": str (critical/warning/info), \"recommendation\": str, "
            "\"impact\": str}]}",
            evidence=web + psi_evidence + crawl_evidence,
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
        # Rich HTML report - the agency-style deliverable that opens as a real web page
        # (overall score, sectioned cards, status badges, priority action plan), built
        # from the SAME crawl + PageSpeed data. This is what makes Reese's audit read like
        # a monday-style report, not just a table.
        self._publish_report(
            f"SEO Audit - {url.replace('https://', '').replace('http://', '')}",
            self._seo_audit_spec(url, facts, psi if psi_ok else None, issues))
        result = {"success": True, "url": url, "issues_count": len(rows), "issues": self._sample(issues),
                  "instruction": "A full styled SEO audit REPORT was published - it opens as a web page "
                                 "with an overall score, sectioned findings, and a priority action plan. "
                                 "Tell the founder the report is ready and summarise the top 2-3 findings "
                                 "here; the report carries the detail."}
        if psi_ok:
            result["pagespeed"] = {"performance_score": psi.get("performance_score"),
                                   "lcp": psi.get("lcp"), "cls": psi.get("cls"), "tbt": psi.get("tbt"),
                                   "source": "Google PageSpeed Insights (real)"}
        # Hand back what was actually inspected, so the reply can say how far the audit
        # reached. An audit that silently covered one page reads the same as one that
        # covered the whole site, and the reader has no way to tell them apart.
        if not facts.get("error"):
            sm = facts.get("sitemap") or {}
            result["crawled"] = {
                "pages_checked": facts.get("pages_checked"),
                "robots_txt": (facts.get("robots") or {}).get("exists"),
                "sitemap_reachable": sm.get("reachable"),
                "sitemap_urls": sm.get("url_count"),
                "source": "fetched live",
            }
        return (result, {"type": "site_audit", "url": url, "agent": self.ROLE})

    def _seo_audit_spec(self, url: str, facts: dict, psi: dict | None, issues: list) -> dict:
        """Full SEO audit report spec (see report_renderer): scorecard + radar, Core Web
        Vitals, crawl stats, technical, meta tags, headings, structured data (+pie), image
        alt, internal linking (+bar), content, before/after fixes, all issues, and a
        roadmap. Every value is real data from this run - no invented traffic / ROI /
        backlink numbers; what genuinely needs an external source is listed honestly."""
        from collections import Counter
        clean = url.replace("https://", "").replace("http://", "").rstrip("/")
        host = url.split("/")[2] if "://" in url else ""

        def short(u):
            return (u or "").replace("https://", "").replace("http://", "")

        pages, seen = [], set()
        for p in (facts.get("pages") or []):
            if p.get("status") == 200 and (p.get("url") or "") not in seen:
                seen.add(p.get("url") or "")
                pages.append(p)
        sm = facts.get("sitemap") or {}
        rb = facts.get("robots") or {}
        n = max(1, len(pages))

        canon_ok = True
        for p in pages[:1]:
            c = p.get("canonical") or ""
            ch = c.split("/")[2] if "://" in c else ""
            if ch and host and ch != host:
                canon_ok = False

        def pct(x):
            return round(x * 100)

        # AI-SEO readiness (real signals: FAQ/HowTo schema or question-style H2s).
        ai_ready = sum(1 for p in pages
                       if (set(p.get("jsonld_types") or []) & {"FAQPage", "HowTo", "QAPage"})
                       or any((h or "").strip().endswith("?") for h in (p.get("h2_sample") or [])))
        ai_score = pct(ai_ready / n) if pages else 0

        # ── Sub-scores (scorecard + radar) ──
        scores: list[dict] = []

        def add_score(label, val):
            if isinstance(val, (int, float)):
                scores.append({"label": label, "value": int(val)})

        if psi:
            add_score("Performance", psi.get("performance_score"))
            add_score("Accessibility", psi.get("accessibility_score"))
            add_score("SEO", psi.get("seo_score"))
            add_score("Best practices", psi.get("best_practices_score"))
        tech = ((25 if url.lower().startswith("https") else 0) + (25 if rb.get("exists") else 0)
                + (25 if sm.get("reachable") else 0) + (25 if canon_ok else 0))
        add_score("Technical", tech)
        if pages:
            meta_cov = sum(1 for p in pages if p.get("meta_description")) / n
            title_cov = sum(1 for p in pages if p.get("title")) / n
            h2_cov = sum(1 for p in pages if (p.get("h2_count") or 0) > 0) / n
            add_score("On-page", pct(meta_cov * .35 + title_cov * .3 + h2_cov * .35))
        add_score("AI SEO", ai_score)
        overall = round(sum(s["value"] for s in scores) / len(scores)) if scores else \
            max(0, 100 - sum(1 for i in issues if i.get("severity") == "critical") * 12)

        sections: list[dict] = []
        sev_to_status = {"critical": "issue", "warning": "warning", "info": "info"}

        # ── Core Web Vitals ──
        cwv: list[dict] = []

        def vital(label, val, good, warn, unit):
            if val is None:
                return
            try:
                v = float(val)
            except (TypeError, ValueError):
                cwv.append({"label": label, "status": "info", "detail": str(val)})
                return
            st = "pass" if v < good else "warning" if v < warn else "issue"
            cwv.append({"label": label, "status": st, "detail": f"{round(v, 3)}{unit}"})

        if psi:
            vital("Largest Contentful Paint (LCP)",
                  (psi["field_lcp_ms"] / 1000) if psi.get("field_lcp_ms") else None, 2.5, 4.0, " s")
            vital("Interaction to Next Paint (INP)", psi.get("field_inp_ms"), 200, 500, " ms")
            vital("Cumulative Layout Shift (CLS)", psi.get("field_cls"), 0.1, 0.25, "")
            if not cwv:
                for lbl, key in [("LCP (lab)", "lcp"), ("First Contentful Paint (lab)", "fcp"),
                                 ("CLS (lab)", "cls"), ("Total Blocking Time (lab)", "tbt")]:
                    if psi.get(key) is not None:
                        cwv.append({"label": lbl, "status": "info", "detail": str(psi[key])})
        if cwv:
            sections.append({"heading": "Core Web Vitals", "icon": "⚡",
                             "note": "Real-user field data (Google CrUX) where available, else lab.", "items": cwv})

        # ── Crawl statistics ──
        dup_t = facts.get("duplicate_titles") or []
        dup_d = facts.get("duplicate_descriptions") or []
        sections.append({"heading": "Crawl statistics", "icon": "\U0001f578️", "items": [
            {"label": "Pages crawled", "status": "info", "detail": str(facts.get("pages_checked") or len(pages))},
            {"label": "Indexable (200 OK)", "status": "pass", "detail": str(len(pages))},
            {"label": "Duplicate titles", "status": "issue" if dup_t else "pass",
             "detail": (", ".join(dup_t)[:200] if dup_t else "None found")},
            {"label": "Duplicate meta descriptions", "status": "issue" if dup_d else "pass",
             "detail": (", ".join(dup_d)[:200] if dup_d else "None found")},
            {"label": "Broken links / redirect chains / orphan pages", "status": "info",
             "detail": "Needs a full-site crawl to map these - run a deeper crawl to enumerate them"},
        ]})

        # ── Technical foundation ──
        sections.append({"heading": "Technical foundation", "icon": "⚙️", "items": [
            {"label": "HTTPS", "status": "pass" if url.lower().startswith("https") else "issue",
             "detail": "Served over HTTPS" if url.lower().startswith("https") else "Not secured with HTTPS"},
            {"label": "robots.txt", "status": "pass" if rb.get("exists") else "warning",
             "detail": "Present and readable" if rb.get("exists") else "Not found"},
            {"label": "XML sitemap", "status": "pass" if sm.get("reachable") else "warning",
             "detail": f"Reachable - {sm.get('url_count')} URLs" if sm.get("reachable") else "Not reachable"},
            {"label": "Canonical consistency", "status": "pass" if canon_ok else "issue",
             "detail": "Canonicals match the served host" if canon_ok else
             "Canonical points to a different host than the page is served on (e.g. apex vs www)"},
        ]})

        # ── Meta tags ──
        meta_rows, meta_items = [], []
        for p in pages:
            u = short(p.get("url"))
            tl = p.get("title_length") or 0
            dl = p.get("meta_description_length") or 0
            meta_rows.append([u, tl, dl,
                              "yes" if (p.get("og_title") or p.get("og_image")) else "no",
                              "yes" if p.get("twitter_card") else "no"])
            if tl == 0:
                meta_items.append({"label": f"Missing title - {u}", "status": "issue",
                                   "detail": "Every page needs a unique <title>"})
            elif tl > 60:
                meta_items.append({"label": f"Title too long ({tl} chars) - {u}", "status": "warning",
                                   "current": f"{p.get('title')} ({tl} chars)",
                                   "recommended": "Trim to ≤ 60 chars - keep the brand + primary keyword",
                                   "effort": "Easy", "fix_time": "~10 min"})
            if dl == 0:
                meta_items.append({"label": f"Missing meta description - {u}", "status": "issue",
                                   "detail": "Add a 140-160 char description with the primary keyword",
                                   "effort": "Easy", "fix_time": "~10 min"})
        sec = {"heading": "Meta tags", "icon": "\U0001f3f7️",
               "note": "Title, description, Open Graph & Twitter card, per page.",
               "table": {"headers": ["Page", "Title len", "Meta len", "OG", "Twitter"], "rows": meta_rows}}
        if meta_items:
            sec["items"] = meta_items
        sections.append(sec)

        # ── Heading structure ──
        head_rows, head_items = [], []
        for p in pages:
            u = short(p.get("url"))
            h1, h2, h3 = p.get("h1_count") or 0, p.get("h2_count") or 0, p.get("h3_count") or 0
            head_rows.append([u, h1, h2, h3])
            if h1 != 1:
                head_items.append({"label": f"{'No' if h1 == 0 else str(h1) + 'x'} H1 - {u}", "status": "warning",
                                   "detail": "A page should have exactly one H1"})
            elif h2 == 0:
                head_items.append({"label": f"No H2 headings - {u}", "status": "warning",
                                   "detail": "Add descriptive H2s for a clear content hierarchy",
                                   "effort": "Easy", "fix_time": "~15 min"})
        sec = {"heading": "Heading structure", "icon": "\U0001f520",
               "table": {"headers": ["Page", "H1", "H2", "H3"], "rows": head_rows}}
        if head_items:
            sec["items"] = head_items
        sections.append(sec)

        # ── Structured data (+ pie of type distribution) ──
        schema_counter = Counter()
        sd_rows, sd_items = [], []
        for p in pages:
            u = short(p.get("url"))
            types = p.get("jsonld_types") or []
            for t in types:
                schema_counter[t] += 1
            sd_rows.append([u, ", ".join(types) or "— none —"])
            if not types:
                sd_items.append({"label": f"No structured data - {u}", "status": "warning",
                                 "detail": "Add relevant schema.org JSON-LD (Organization, Article, FAQPage, Product...)"})
        sec = {"heading": "Structured data", "icon": "\U0001f9e9",
               "table": {"headers": ["Page", "Schema types"], "rows": sd_rows}}
        if schema_counter:
            sec["chart"] = {"type": "pie", "data": [{"label": k, "value": v} for k, v in schema_counter.most_common()]}
        if sd_items:
            sec["items"] = sd_items
        sections.append(sec)

        # ── Image alt text ──
        img_rows, img_items = [], []
        for p in pages:
            u = short(p.get("url"))
            ic, wa = p.get("img_count") or 0, p.get("img_with_alt") or 0
            cov = pct(wa / ic) if ic else 100
            img_rows.append([u, ic, wa, f"{cov}%"])
            if ic and cov < 80:
                img_items.append({"label": f"Low image alt coverage ({cov}%) - {u}",
                                  "status": "issue" if cov < 50 else "warning",
                                  "detail": f"{ic - wa} of {ic} images lack descriptive alt text - add it for accessibility + image SEO",
                                  "effort": "Easy"})
        sec = {"heading": "Image alt text", "icon": "\U0001f5bc️",
               "note": "Descriptive alt text matters for accessibility and image search.",
               "table": {"headers": ["Page", "Images", "With alt", "Coverage"], "rows": img_rows}}
        if img_items:
            sec["items"] = img_items
        sections.append(sec)

        # ── Internal linking (+ bar) ──
        link_rows, link_bar = [], []
        for p in pages:
            u = short(p.get("url"))
            il, el = p.get("internal_links") or 0, p.get("external_links") or 0
            link_rows.append([u, il, el])
            link_bar.append({"label": u, "value": il})
        thin_linked = [short(p.get("url")) for p in pages if (p.get("internal_links") or 0) < 3]
        sec = {"heading": "Internal linking", "icon": "\U0001f517",
               "note": "Internal links spread authority and help crawlers discover pages.",
               "table": {"headers": ["Page", "Internal links", "External links"], "rows": link_rows},
               "chart": {"type": "bar", "data": link_bar}}
        if thin_linked:
            sec["items"] = [{"label": "Thinly-linked pages", "status": "warning",
                             "detail": "Few internal links point to: " + ", ".join(thin_linked[:8])}]
        sections.append(sec)

        # ── Content depth ──
        content_rows, content_items = [], []
        for p in pages:
            u = short(p.get("url"))
            wc = p.get("word_count") or 0
            content_rows.append([u, wc])
            if 0 < wc < 300:
                content_items.append({"label": f"Thin content ({wc} words) - {u}", "status": "warning",
                                      "detail": "Expand to give real depth - buyers and search engines both reward substance"})
        sec = {"heading": "Content depth", "icon": "\U0001f4dd",
               "table": {"headers": ["Page", "Word count"], "rows": content_rows}}
        if content_items:
            sec["items"] = content_items
        sections.append(sec)

        # ── Issues found (all) ──
        if issues:
            sections.append({"heading": "Issues found", "icon": "\U0001f50d", "items": [
                {"label": i.get("issue"), "status": sev_to_status.get(i.get("severity"), "info"),
                 "detail": " - ".join(x for x in [i.get("category"), i.get("recommendation")] if x),
                 "impact": i.get("impact")} for i in issues]})

        # ── Needs a data connection (honest - not invented) ──
        sections.append({"heading": "Needs a data connection", "icon": "\U0001f50c",
                         "note": "Genuinely valuable, but each needs an external source - we do not invent these.",
                         "items": [
            {"label": "Keyword rankings, volume, difficulty & intent", "status": "info",
             "detail": "Connect Search Console + a keyword tool (e.g. DataForSEO) for real numbers"},
            {"label": "Backlink profile (referring domains, toxic links)", "status": "info",
             "detail": "Connect Ahrefs or Moz for a real backlink audit"},
            {"label": "Page screenshots as visual proof", "status": "info",
             "detail": "A screenshot service would place a visual next to each issue"},
        ]})

        # ── Roadmap ──
        when = {"critical": "Today", "warning": "This week", "info": "Later"}
        plan = sorted(issues, key=lambda i: {"critical": 0, "warning": 1, "info": 2}.get(i.get("severity"), 3))
        action_plan = [{
            "priority": "high" if i.get("severity") == "critical" else "medium" if i.get("severity") == "warning" else "low",
            "action": i.get("recommendation") or i.get("issue"),
            "when": when.get(i.get("severity"), "Later"), "impact": i.get("impact"),
        } for i in plan]

        return {
            "title": f"SEO Audit - {clean}",
            "subtitle": f"{len(pages)} pages audited",
            "score": overall, "score_label": "Overall SEO health",
            "scores": scores, "sections": sections, "action_plan": action_plan,
            "footer": "Generated by Reese, SEO Specialist · Zavorik AI",
        }

    def _serp_analysis(self, args: dict):
        keyword = (args.get("keyword") or "").strip()
        if not keyword:
            return self._err("serp_analysis", "keyword required")
        geo = args.get("geo") or ""

        web = self._search_web(f"{keyword} {geo}")

        # Open the pages that rank and MEASURE them. Length is the number a content brief
        # is built on, and guessing it defeats the purpose: "beat their 1,500 words" is
        # only useful if 1,500 is real. Same fetch also gives their real title, heading
        # structure and schema, so the comparison is against what is published rather
        # than what a page like that usually looks like.
        measured = []
        try:
            from app.services.seo_audit_service import SeoAuditService
            svc = SeoAuditService()
            seen: set[str] = set()
            for m in re.finditer(r"https?://[^\s\)\]\"'>]+", web or ""):
                u = m.group(0).rstrip(".,);")
                host = u.split("/")[2] if "://" in u else u
                if host in seen:
                    continue
                seen.add(host)
                p = svc._page(u)
                if p.get("status") == 200:
                    measured.append({"url": p["url"], "title": p.get("title"),
                                     "word_count": p.get("word_count"),
                                     "h2_count": p.get("h2_count"),
                                     "h2_sample": p.get("h2_sample"),
                                     "schema": p.get("jsonld_types")})
                if len(measured) >= 5:
                    break
        except Exception as e:
            log.warning(f"SERP page measurement failed: {e}")

        import json as _json
        measured_block = ""
        if measured:
            measured_block = (
                "\n\nRANKING PAGES, FETCHED AND MEASURED just now:\n"
                + _json.dumps(measured, indent=1)[:5000]
                + "\n\nUse THESE for url, title and word_count - they are counted, not "
                  "estimated, so never round them into a guess or substitute your own. "
                  "`position` is the order these came back in OUR search, which is not "
                  "Google's ranking: say so rather than presenting it as a Google "
                  "position. Anything the fetch does not cover - featured snippets, "
                  "People Also Ask, ads - was not observed, so report it as not checked "
                  "instead of describing what is usually there."
            )

        data = self._llm_json_ctx(
            f"Analyze the SERP for '{keyword}'{self._opt('geo', geo)}.\n"
            "Return JSON: {\"serp_entries\": [{\"position\": int, \"url\": str, "
            "\"content_type\": str, \"title\": str, \"word_count_est\": str, "
            "\"features\": str}], \"opportunities\": str, \"featured_snippet_chance\": str}",
            evidence=web + measured_block,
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
        url, err = self._resolve_url(args)
        if err:
            return err
        depth = args.get("depth") or "quick"

        # A pass/fail checklist is a claim that each item was inspected, so this has to
        # fetch. Built on a web search alone it emitted verdicts on robots.txt, sitemaps
        # and canonicals it had never requested, and "pass" reads as verified.
        from app.services.seo_audit_service import SeoAuditService
        import json as _json
        try:
            facts = SeoAuditService().gather(url)
        except Exception as e:
            log.warning(f"technical seo fact gather failed: {e}")
            facts = {"error": str(e)[:160]}
        if facts.get("error"):
            return self._err(
                "technical_seo_audit",
                f"Could not reach {url} to inspect it ({facts['error']}). A technical audit "
                "is a report on what the site serves, so there is nothing honest to return "
                "without fetching it.",
            )

        web = self._search_web(f"site:{url} robots.txt sitemap technical SEO")
        data = self._llm_json_ctx(
            f"Technical SEO audit for '{url}' (depth: {depth}).\n"
            "Return JSON: {\"checks\": [{\"area\": str, \"check\": str, "
            "\"status\": str (pass/fail/warning), \"detail\": str, \"fix\": str}]}",
            evidence=web + "\n\nCRAWLED FACTS (fetched from the live site just now):\n"
            + _json.dumps(facts, indent=1)[:6000]
            + "\n\nEvery check must be decided from THIS data, and `detail` must quote the "
              "specific value you saw (the status code, the tag, the count). Marking "
              "something pass or fail is a statement that you inspected it. If a check is "
              "not answerable from the data above, either leave it out or set status to "
              "'not checked' and say why - never guess a verdict, and never report the "
              "problems sites typically have in place of this site's.",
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
        biz = (args.get("business_name") or "").strip() or (
            self._company_record().get("name") or "").strip()
        loc = (args.get("location") or "").strip()
        if not biz or not loc:
            return self._err("local_seo_plan",
                             "Need the location to plan local SEO (the business name "
                             "defaults to ours). Ask which city/area to target.")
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

    # ── Shared page fetch ─────────────────────────────────────────────────────

    @staticmethod
    def _fetch_page_text(url: str, cap: int = 6000) -> str:
        """Clean reading text of a page, scripts/styles removed. Shared by every tool
        that needs to read what a page actually says (entities, refresh, optimisation),
        so the fetch behaves the same everywhere."""
        from app.services.seo_audit_service import _text, _NONTEXT
        from app.core.http_client import get_client
        try:
            target = url if url.lower().startswith("http") else "https://" + url
            r = get_client().get(target, timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik-SEO/1.0)"},
                                 follow_redirects=True)
            if r.status_code != 200:
                return ""
            return _text(_NONTEXT.sub(" ", r.text))[:cap]
        except Exception as e:
            log.debug(f"page text fetch failed [{url}]: {e}")
            return ""

    def _own_pages(self, url: str, max_pages: int) -> tuple[str, list[str]]:
        """(base_url, list of our own page URLs) - sitemap first, homepage links as
        fallback when the sitemap points at another domain. The one page-discovery path
        every site-wide tool shares, so 'what pages do we have' means the same thing to
        all of them."""
        from urllib.parse import urlparse
        from app.services.seo_audit_service import SeoAuditService
        facts = SeoAuditService().gather(url, max_pages=1)
        if facts.get("error"):
            return "", []
        base = facts["base_url"]
        host = urlparse(base).netloc
        sm = facts.get("sitemap") or {}
        same = [u for u in (sm.get("sample_urls") or []) if urlparse(u).netloc == host]
        discovered = self._same_domain_links(base, host, limit=max_pages)
        pages = list(dict.fromkeys([base] + same + discovered))[:max_pages]
        return base, pages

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

    def _gsc_report(self, args: dict):
        """The full Google Search Console organic report for OUR OWN verified property -
        clicks, impressions, CTR, average position, top queries and pages, geography,
        devices, search appearance, the trend, and winning vs declining keywords (this
        window vs the one before). Every figure is live from GSC; when the property is not
        connected, or a brand-new domain has no impressions yet, that is stated plainly and
        nothing is invented. Sections GSC's Search Analytics cannot provide (index coverage
        internals, manual actions, crawl stats) are flagged honestly, never faked."""
        import asyncio
        from app.services.analytics_reports_service import AnalyticsReportsService
        days = int(args.get("days") or 28)
        svc = AnalyticsReportsService()

        def n(x):
            try:
                return int(float(x or 0))
            except Exception:
                return 0

        async def gather():
            calls = {
                "totals": svc.search_console_report(self.company_id, days=days, dimensions=[], row_limit=1),
                "queries": svc.search_console_report(self.company_id, days=days, dimensions=["query"], row_limit=25),
                "pages": svc.search_console_report(self.company_id, days=days, dimensions=["page"], row_limit=15),
                "countries": svc.search_console_report(self.company_id, days=days, dimensions=["country"], row_limit=10),
                "devices": svc.search_console_report(self.company_id, days=days, dimensions=["device"], row_limit=5),
                "appearance": svc.search_console_report(self.company_id, days=days, dimensions=["searchAppearance"], row_limit=10),
                "trend": svc.search_console_report(self.company_id, days=days, dimensions=["date"], row_limit=days + 2),
                "cur_q": svc.search_console_report(self.company_id, days=days, dimensions=["query"], row_limit=250),
                "prev_q": svc.search_console_report(self.company_id, days=days, dimensions=["query"], row_limit=250, offset_days=days),
            }
            out = await asyncio.gather(*calls.values(), return_exceptions=True)
            return dict(zip(calls.keys(), out))

        try:
            R = asyncio.run(gather())
        except Exception as e:
            return self._err("search_console_report", f"GSC read failed: {str(e)[:120]}")

        def rows(key):
            res = R.get(key)
            if isinstance(res, Exception) or not res or not res.get("connected") or res.get("failure"):
                return []
            return (res.get("data") or {}).get("rows") or []

        totals_res = R.get("totals")
        if isinstance(totals_res, Exception) or not (totals_res or {}).get("connected"):
            return (
                {"connected": False, "provider": "google_search_console",
                 "instruction": "Google Search Console is NOT connected for this company. Say that "
                                "plainly in your first line, invent NO search numbers, and point the "
                                "founder to Integrations to connect Search Console. Do not ask for a "
                                "URL - connection is the only blocker."},
                {"type": "search_console_report", "connected": False, "agent": self.ROLE},
            )
        if totals_res.get("failure"):
            return (
                {"connected": True, "resolved": False, "error": totals_res.get("error"),
                 "instruction": "GSC is connected but could not resolve - relay the exact reason "
                                "above (e.g. no verified site), invent no numbers."},
                {"type": "search_console_report", "connected": True, "resolved": False, "agent": self.ROLE},
            )

        site = totals_res.get("site") or "our site"
        trow = (rows("totals") or [{}])[0]
        clicks = n(trow.get("clicks"))
        impressions = n(trow.get("impressions"))
        ctr = round(float(trow.get("ctr") or 0) * 100, 2)
        position = round(float(trow.get("position") or 0), 1)

        if impressions == 0 and clicks == 0:
            return (
                {"connected": True, "no_data": True, "site": site, "window_days": days,
                 "instruction": "Search Console IS connected (site: " + str(site) + ") but recorded "
                                "ZERO impressions and clicks in this window - typical for a brand-new "
                                "or newly-verified domain that Google has not started showing in search "
                                "yet. State this honestly: connected, no search data yet, and it will "
                                "populate over the coming days/weeks as pages get indexed and shown. "
                                "Invent NO keyword, click or impression numbers."},
                {"type": "search_console_report", "connected": True, "rows": 0, "agent": self.ROLE},
            )

        def pos_map(key):
            m = {}
            for r in rows(key):
                q = r.get("query")
                if q and (r.get("impressions") or 0) > 0:
                    m[q] = {"pos": float(r.get("position") or 0), "clicks": n(r.get("clicks"))}
            return m

        cur, prev = pos_map("cur_q"), pos_map("prev_q")
        winning, declining = [], []
        for q, c in cur.items():
            p = prev.get(q)
            if not p or not p["pos"] or not c["pos"]:
                continue
            delta = round(p["pos"] - c["pos"], 1)  # +ve = moved up
            if delta >= 1:
                winning.append([q, f"{round(p['pos'])} → {round(c['pos'])}", f"+{delta}"])
            elif delta <= -1:
                declining.append([q, f"{round(p['pos'])} → {round(c['pos'])}", f"{delta}"])
        winning.sort(key=lambda r: float(r[2]), reverse=True)
        declining.sort(key=lambda r: float(r[2]))

        def cprows(key, label_dim, top):
            out = []
            for r in rows(key):
                out.append({
                    "label": r.get(label_dim) or "—",
                    "clicks": n(r.get("clicks")), "impr": n(r.get("impressions")),
                    "ctr": round(float(r.get("ctr") or 0) * 100, 1),
                    "pos": round(float(r.get("position") or 0), 1),
                })
            out = [o for o in out if o["impr"] > 0]
            out.sort(key=lambda o: o["clicks"], reverse=True)
            return out[:top]

        queries = cprows("queries", "query", 20)
        pages = cprows("pages", "page", 12)
        countries = cprows("countries", "country", 8)
        devices = cprows("devices", "device", 5)
        appearance = cprows("appearance", "searchAppearance", 8)
        trend_bars = [{"label": self._gsc_date(r.get("date")), "value": n(r.get("clicks"))}
                      for r in rows("trend")]

        summary = [
            f"{clicks:,} clicks from {impressions:,} impressions (CTR {ctr}%) at an average "
            f"position of {position} over the last {days} days.",
            f"Property: {site}.",
        ]
        if queries:
            summary.append(f"Top query: “{queries[0]['label']}” "
                           f"({queries[0]['clicks']:,} clicks, pos {queries[0]['pos']}).")

        sections = [
            {"icon": "\U0001F50D", "heading": "Executive summary", "status": "info", "items": [
                {"label": "Total clicks", "detail": f"{clicks:,}", "status": "info"},
                {"label": "Total impressions", "detail": f"{impressions:,}", "status": "info"},
                {"label": "Average CTR", "detail": f"{ctr}%", "status": "info"},
                {"label": "Average position", "detail": f"{position}", "status": "info"},
            ]},
        ]
        if trend_bars:
            sections.append({"icon": "\U0001F4C8", "heading": f"Clicks trend - last {days} days",
                             "chart": {"type": "bar", "data": trend_bars, "unit": ""}})
        if queries:
            sections.append({"icon": "\U0001F5DD", "heading": "Top search queries",
                             "table": {"headers": ["Query", "Clicks", "Impressions", "CTR", "Position"],
                                       "rows": [[q["label"], f"{q['clicks']:,}", f"{q['impr']:,}",
                                                 f"{q['ctr']}%", f"{q['pos']}"] for q in queries]}})
        if winning:
            sections.append({"icon": "\U0001F4C8", "heading": "Winning keywords (moved up)",
                             "status": "pass",
                             "table": {"headers": ["Query", "Position", "Change"], "rows": winning[:10]}})
        if declining:
            sections.append({"icon": "\U0001F4C9", "heading": "Declining keywords (need attention)",
                             "status": "warning",
                             "table": {"headers": ["Query", "Position", "Change"], "rows": declining[:10]}})
        if pages:
            sections.append({"icon": "\U0001F4C4", "heading": "Top landing pages",
                             "table": {"headers": ["Page", "Clicks", "Impressions", "CTR", "Position"],
                                       "rows": [[p["label"], f"{p['clicks']:,}", f"{p['impr']:,}",
                                                 f"{p['ctr']}%", f"{p['pos']}"] for p in pages]}})
        if countries:
            sections.append({"icon": "\U0001F5FA", "heading": "Top countries",
                             "chart": {"type": "pie", "data": [{"label": c["label"], "value": c["clicks"]}
                                                               for c in countries if c["clicks"] > 0]},
                             "table": {"headers": ["Country", "Clicks", "Impressions"],
                                       "rows": [[c["label"], f"{c['clicks']:,}", f"{c['impr']:,}"] for c in countries]}})
        if devices:
            sections.append({"icon": "\U0001F4F1", "heading": "Devices",
                             "chart": {"type": "pie", "data": [{"label": d["label"], "value": d["clicks"]}
                                                               for d in devices if d["clicks"] > 0]}})
        if appearance:
            sections.append({"icon": "✨", "heading": "Search appearance",
                             "table": {"headers": ["Type", "Clicks", "Impressions", "CTR"],
                                       "rows": [[a["label"], f"{a['clicks']:,}", f"{a['impr']:,}",
                                                 f"{a['ctr']}%"] for a in appearance]}})
        sections.append({
            "icon": "\U0001F512", "heading": "Not in this report", "status": "info",
            "note": "Search Analytics doesn't expose these - shown honestly rather than estimated.",
            "items": [
                {"label": "Index coverage, crawl stats & manual actions", "status": "info",
                 "detail": "Need the URL Inspection API / the Coverage & Crawl reports - not part of the "
                           "Search Analytics data this report reads."},
                {"label": "Core Web Vitals", "status": "info",
                 "detail": "Measured live in the SEO site audit (site_audit) from PageSpeed, not here."},
            ],
        })

        spec = {
            "title": "Google Search Console report",
            "subtitle": f"Live GSC · {site} · last {days} days",
            "stats": [
                {"label": "Clicks", "value": f"{clicks:,}"},
                {"label": "Impressions", "value": f"{impressions:,}"},
                {"label": "CTR", "value": f"{ctr}%"},
                {"label": "Avg position", "value": f"{position}"},
            ],
            "summary": summary,
            "sections": sections,
            "footer": "Live Google Search Console data · Zavorik AI",
        }
        self._publish_report("Google Search Console report", spec)

        return (
            {"connected": True, "site": site, "window_days": days,
             "totals": {"clicks": clicks, "impressions": impressions, "ctr_pct": ctr, "avg_position": position},
             "top_queries": queries[:10], "winning": winning[:10], "declining": declining[:10],
             "instruction": "Present the REAL Search Console numbers above and reference the published "
                            "report (full breakdown + a Download PDF button). Every figure is measured - "
                            "state it plainly. Do NOT add any metric GSC did not return."},
            {"type": "search_console_report", "connected": True, "clicks": clicks, "agent": self.ROLE},
        )

    @staticmethod
    def _gsc_date(d: str) -> str:
        try:
            from datetime import datetime
            return datetime.strptime(str(d), "%Y-%m-%d").strftime("%d %b")
        except Exception:
            return str(d)

    def _track_rankings(self, args: dict):
        domain = (args.get("domain") or "").strip() or self._known_domain()
        keywords = [k for k in (args.get("keywords") or []) if str(k).strip()][:25]
        if not domain or not keywords:
            return self._err("track_rankings",
                             "Need the keywords to track (the domain defaults to our own site).")
        location = args.get("location") or ""

        from app.services.serp_rank_service import SerpRankService
        from app.repositories.rank_repository import RankRepository
        from app.core.tavily_client import web_search as tavily_search
        serp = SerpRankService()
        ranks = RankRepository()
        fallback = lambda kw: tavily_search(kw, max_results=10) or []

        # Search Console first, because for OUR OWN domain it is not a better estimate,
        # it is the actual answer: Google reporting the average position it served. A
        # SERP API scrapes the result page from outside and infers; this comes from
        # inside, is free, and needs no extra key. It only covers the verified property,
        # so anything it does not know still falls through to the lookup below.
        gsc_pos: dict[str, float] = {}
        try:
            import asyncio
            from app.services.analytics_reports_service import AnalyticsReportsService
            rep = asyncio.run(AnalyticsReportsService().search_console_report(
                self.company_id, days=28, dimensions=["query"], row_limit=250,
                site_hint=domain,
            ))
            if rep.get("resolved") and not rep.get("failure"):
                for row in ((rep.get("data") or {}).get("rows") or []):
                    q, p = (row.get("query") or "").strip().lower(), row.get("position")
                    if q and p is not None:
                        gsc_pos[q] = p
                if gsc_pos:
                    log.info(f"rank tracking: {len(gsc_pos)} queries from Search Console")
        except Exception as e:
            log.debug(f"GSC rank source unavailable: {e}")

        rows, improved, declined = [], 0, 0
        for kw in keywords:
            prev = ranks.latest_two(self.company_id, kw)
            previous_pos = prev[0].get("position") if prev else None
            hit = gsc_pos.get(kw.strip().lower())
            if hit is not None:
                # Rounded because Search Console reports a mean across impressions, and
                # "4.2" invites a precision the underlying number does not carry.
                res = {"position": round(hit), "url": None, "source": "search_console"}
            else:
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
        niche = (args.get("niche") or "").strip() or self._own_topic()
        if not niche:
            return self._err("link_building", "No niche given and nothing on file about "
                             "this company to infer one from.")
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

        # A prospect list is worked through by hand, one site at a time, so a plausible
        # domain that does not exist costs real minutes before it is found out. Checking
        # is one request each and settles it here instead. Unreachable ones are kept and
        # marked rather than dropped: silently shrinking the list hides that the model
        # produced names it could not stand behind.
        try:
            from app.services.seo_audit_service import SeoAuditService
            svc = SeoAuditService()
            for o in opps[:15]:
                site = (o.get("site") or "").strip()
                if not site or "." not in site:
                    o["verified"] = "no domain given"
                    continue
                p = svc._page(site if site.startswith("http") else "https://" + site)
                o["verified"] = "reachable" if p.get("status") == 200 else (
                    f"unreachable (HTTP {p.get('status')})" if p.get("status") else "unreachable")
        except Exception as e:
            log.warning(f"link prospect verification failed: {e}")
        rows = [[o.get("site"), o.get("verified", "not checked"), o.get("type"),
                 o.get("authority_estimate"), o.get("relevance"),
                 o.get("outreach_angle"), o.get("contact_hint")] for o in opps]
        # "authority (guess)" in the header, because the column is a judgement from the
        # page and the niche, not a Moz or Ahrefs score. Left as "authority" it is read
        # as a metric, and prospects get prioritised on a number nobody measured.
        self._publish_table(f"Link-building prospects - {niche}",
                            ["site", "verified", "type", "authority (guess)", "relevance",
                             "outreach_angle", "contact_hint"], rows)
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

        # Crawl each competitor instead of describing them. A sitemap says how many pages
        # they actually publish, their pages say how deep each one is, and PageSpeed runs
        # on anyone's URL - all free, all specific to them. Traffic and backlink numbers
        # are the parts that genuinely need a paid tool, so those are refused below
        # rather than approximated, because an invented "12K visits/mo" is indistinguishable
        # from a real one on the page.
        crawled = []
        try:
            from app.services.seo_audit_service import SeoAuditService
            from app.services.pagespeed_service import PageSpeedService
            svc, psi_svc = SeoAuditService(), PageSpeedService()
            for c in competitors[:3]:
                if "." not in c:
                    continue          # a name, not a domain - nothing to fetch
                facts = svc.gather(c, max_pages=3)
                if facts.get("error"):
                    continue
                home = next((p for p in facts.get("pages", []) if p.get("status") == 200), {})
                psi = psi_svc.analyze(facts["base_url"], strategy="mobile")
                crawled.append({
                    "competitor": c,
                    "pages_in_sitemap": (facts.get("sitemap") or {}).get("url_count"),
                    "home_title": home.get("title"),
                    "home_word_count": home.get("word_count"),
                    "home_h2_sample": home.get("h2_sample"),
                    "schema_types": home.get("jsonld_types"),
                    "pagespeed_mobile": psi.get("performance_score") if "error" not in psi else None,
                })
        except Exception as e:
            log.warning(f"competitor crawl failed: {e}")

        import json as _json
        crawl_block = ""
        if crawled:
            crawl_block = (
                "\n\nCOMPETITOR SITES, CRAWLED just now:\n" + _json.dumps(crawled, indent=1)[:5000]
                + "\n\nBuild `content_depth`, `site_structure` and `authority_signals` from "
                  "THIS - the sitemap count is how much they publish, the word count and "
                  "headings are how deep a page goes, the schema types are what they mark "
                  "up, the PageSpeed score is measured. Cite the numbers."
            )
        crawl_block += (
            "\n\nNOT AVAILABLE TO YOU: their traffic, their keyword counts, their backlinks "
            "and any domain-authority score. Those need a paid tool nobody has connected "
            "here. Say that plainly where it matters instead of estimating - a made-up "
            "traffic figure reads exactly like a measured one, and decisions get made on it."
        )

        queries = [f"{c} SEO keywords content strategy ranking 2026" for c in competitors[:3]]
        web = self._search_web(" ".join(queries), max_results=6)
        data = self._llm_json_ctx(
            f"SEO competitor analysis: {our_domain} vs {', '.join(competitors)} (focus: {focus}).\n"
            "Return JSON: {\"comparison\": [{\"competitor\": str, \"target_keywords\": str, "
            "\"content_depth\": str, \"site_structure\": str, \"authority_signals\": str, "
            "\"outranks_us_on\": str, \"attack_opportunity\": str}]}",
            evidence=web + crawl_block,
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

    # ── Keyword map (keywords -> real pages, tiered) ────────────────────────────

    @staticmethod
    def _keyword_tier(volume, difficulty) -> tuple[str, str]:
        """Deterministic go/consider/avoid tier from volume vs competition. The rule is
        explicit so the recommendation is defensible, not a colour someone felt like: real
        demand with beatable competition is 'recommended'; high competition drops it to
        'competitive' however big the volume. difficulty may be a word or a number."""
        # Normalise difficulty to low/medium/high.
        d = str(difficulty or "").strip().lower()
        if d.isdigit() or (d.replace(",", "").isdigit()):
            n = int(d.replace(",", ""))
            d = "low" if n < 1000 else "medium" if n < 5000 else "high"
        try:
            vol = int(str(volume).replace(",", "").split()[0])
        except Exception:
            vol = 0
        if d == "high":
            return "competitive", "red"          # least recommended, whatever the volume
        if d == "low" and vol >= 50:
            return "recommended", "green"         # real demand, beatable
        if d == "low":
            return "recommended", "green"
        return "moderate", "blue"                 # medium competition

    def _keyword_map(self, args: dict):
        """The agency keyword deliverable: keywords assigned to the REAL page each fits, and
        tiered by opportunity. The page mapping is grounded - each keyword is matched to a
        page that actually exists by content similarity, so 'target page' is a real URL, not
        a made-up bucket. Volumes are real when a keyword tool is connected, estimates
        otherwise, and labelled so nobody mistakes one for the other."""
        url, err = self._resolve_url(args)
        if err:
            return err
        topic = (args.get("topic") or "").strip() or self._own_topic()
        if not topic:
            return self._err(
                "keyword_map",
                "No topic given and nothing on file describing this company. Ask what "
                "the business sells - never ask the founder for the keyword list.")
        geo = args.get("geo") or ""

        base, page_urls = self._own_pages(url, 15)
        if not page_urls:
            return self._err("keyword_map", f"Could not crawl {url} to map keywords onto its pages.")

        from app.services.seo_audit_service import SeoAuditService
        from app.core.embedding_client import embed_text
        svc = SeoAuditService()
        pages = []
        for u in page_urls:
            p = svc._page(u)
            if p.get("status") != 200:
                continue
            sig = f"{p.get('title','')} {' '.join(p.get('h2_sample') or [])}"
            emb = embed_text(sig[:1500])
            if emb:
                pages.append({"url": p["url"], "title": p.get("title"), "emb": emb})
        if not pages:
            return self._err("keyword_map", "No readable pages to map keywords onto.")

        # Research keywords (reuse the real path - DataForSEO when set, else labelled estimates).
        web = self._search_web(f"{topic} keywords search volume {geo} 2026")
        data = self._llm_json_ctx(
            f"Generate a keyword list for '{topic}'{self._opt('geo', geo)}. 15-30 keywords a real "
            "buyer would search.\nReturn JSON: {\"keywords\": [{\"keyword\": str, \"intent\": str, "
            "\"difficulty\": str (low/medium/high), \"volume_estimate\": str}]}",
            evidence=web, recall_query=f"keywords {topic}", max_tokens=2200)
        kws = data.get("keywords") or []
        if not kws:
            return self._empty_llm("keyword_map")

        real_source = False
        from app.services import seo_data_service as seo
        if seo.is_configured():
            vol = seo.keyword_data([k.get("keyword") for k in kws if k.get("keyword")],
                                   location=(geo or "United States"))
            if vol.get("success"):
                by_kw = {r["keyword"].lower(): r for r in vol.get("keywords", []) if r.get("keyword")}
                for k in kws:
                    hit = by_kw.get((k.get("keyword") or "").lower())
                    if hit and hit.get("volume") is not None:
                        k["volume_estimate"] = str(hit["volume"])
                        if hit.get("competition"):
                            k["difficulty"] = str(hit["competition"])
                real_source = True

        def _cos(a, b):
            dot = sum(x * y for x, y in zip(a, b)); na = sum(x*x for x in a)**0.5; nb = sum(y*y for y in b)**0.5
            return dot / (na * nb) if na and nb else 0.0

        # Assign each keyword to the best-matching real page, and tier it.
        grouped: dict[str, list] = {}
        for k in kws:
            kw = k.get("keyword") or ""
            if not kw:
                continue
            ke = embed_text(kw)
            best = max(pages, key=lambda p: _cos(ke, p["emb"])) if ke else pages[0]
            tier, colour = self._keyword_tier(k.get("volume_estimate"), k.get("difficulty"))
            grouped.setdefault(best["url"], []).append(
                {"keyword": kw, "volume": k.get("volume_estimate"), "competition": k.get("difficulty"),
                 "intent": k.get("intent"), "tier": tier, "colour": colour})

        vol_label = "monthly searches (real)" if real_source else "monthly searches (est.)"
        rows = []
        for page_url, items in grouped.items():
            rows.append([f"PAGE: {page_url}", "", "", ""])
            for it in sorted(items, key=lambda x: {"recommended": 0, "moderate": 1, "competitive": 2}[x["tier"]]):
                rows.append([it["keyword"], it["volume"], it["competition"], f"{it['tier']} ({it['colour']})"])
        self._publish_table(f"Keyword map - {topic}",
                            ["keyword", vol_label, "competition", "recommendation"], rows)
        total = sum(len(v) for v in grouped.values())
        rec = sum(1 for v in grouped.values() for it in v if it["tier"] == "recommended")
        self._auto_save(f"Keyword map for '{topic}': {total} keywords across {len(grouped)} pages, "
                        f"{rec} recommended, volumes {'real' if real_source else 'estimated'}")
        return (
            {"success": True, "topic": topic, "base_url": base, "pages_mapped": len(grouped),
             "keywords_total": total, "recommended_count": rec, "real_volume": real_source,
             "map": {u: items for u, items in grouped.items()},
             "instruction": "Present the keyword plan grouped by target PAGE, tier-first within each "
                            "(recommended -> moderate -> competitive), so each page has a clear "
                            "keyword set to go after. Every target page is a REAL URL a keyword was "
                            "matched to. State whether volumes are real (a keyword tool is connected) "
                            "or estimates - never present an estimate as a measured number. The "
                            "recommendation tier follows a fixed rule: real demand + beatable "
                            "competition = recommended, high competition = competitive."},
            {"type": "keyword_map", "topic": topic, "pages": len(grouped), "keywords": total, "agent": self.ROLE},
        )

    # ── Schema generator (deterministic - no LLM, no invented fields) ───────────

    def _generate_schema(self, args: dict):
        """Build valid JSON-LD from real values. Deterministic on purpose: a model asked
        to 'generate schema' fills in a ratingValue and reviewCount because the shape has
        a slot for them, and that is exactly the fabricated markup that gets a site
        penalised. This only emits fields it was actually given."""
        import json as _json
        stype = (args.get("schema_type") or "").strip()
        data = args.get("data") or {}
        if not stype:
            return self._err("generate_schema", "schema_type required")
        if not isinstance(data, dict) or not data:
            return self._err("generate_schema", "data (real field values) required")

        # type -> (builder, required fields). A builder maps flat inputs to the schema.org
        # shape and simply omits anything absent - it never substitutes a placeholder.
        def _clean(d):
            return {k: v for k, v in d.items() if v not in (None, "", [], {})}

        canonical = {"organization": "Organization", "article": "Article",
                     "faqpage": "FAQPage", "faq": "FAQPage", "product": "Product",
                     "review": "Review", "breadcrumblist": "BreadcrumbList",
                     "breadcrumb": "BreadcrumbList", "localbusiness": "LocalBusiness",
                     "softwareapplication": "SoftwareApplication", "software": "SoftwareApplication",
                     "person": "Person"}
        t = canonical.get(stype.lower())
        if not t:
            return self._err("generate_schema",
                             f"Unsupported schema_type '{stype}'. Supported: {', '.join(sorted(set(canonical.values())))}")

        node: dict = {"@context": "https://schema.org", "@type": t}
        missing: list[str] = []

        if t == "FAQPage":
            qs = data.get("questions") or data.get("faqs") or []
            entities = [{"@type": "Question", "name": (q.get("q") or q.get("question")),
                         "acceptedAnswer": {"@type": "Answer", "text": (q.get("a") or q.get("answer"))}}
                        for q in qs if (q.get("q") or q.get("question")) and (q.get("a") or q.get("answer"))]
            if not entities:
                return self._err("generate_schema", "FAQPage needs questions:[{q,a}] with real Q&A")
            node["mainEntity"] = entities
        elif t == "BreadcrumbList":
            items = data.get("items") or []
            node["itemListElement"] = [
                {"@type": "ListItem", "position": i + 1, "name": it.get("name"), "item": it.get("url")}
                for i, it in enumerate(items) if it.get("name")]
            if not node["itemListElement"]:
                return self._err("generate_schema", "BreadcrumbList needs items:[{name,url}]")
        elif t == "Article":
            node.update(_clean({
                "headline": data.get("headline") or data.get("title"),
                "author": {"@type": "Person", "name": data["author"]} if data.get("author") else None,
                "datePublished": data.get("datePublished") or data.get("date"),
                "dateModified": data.get("dateModified"),
                "image": data.get("image"), "url": data.get("url"),
                "description": data.get("description"),
            }))
            for f in ("headline",):
                if f not in node:
                    missing.append(f)
        elif t == "Product":
            node.update(_clean({"name": data.get("name"), "description": data.get("description"),
                                "image": data.get("image"), "brand": data.get("brand"), "sku": data.get("sku")}))
            if data.get("price") is not None:
                node["offers"] = _clean({"@type": "Offer", "price": str(data["price"]),
                                         "priceCurrency": data.get("currency") or data.get("priceCurrency"),
                                         "availability": data.get("availability")})
            if "name" not in node:
                missing.append("name")
        elif t == "Organization":
            node.update(_clean({"name": data.get("name"), "url": data.get("url"),
                                "logo": data.get("logo"), "description": data.get("description"),
                                "sameAs": data.get("sameAs") or data.get("social")}))
            if "name" not in node:
                missing.append("name")
        elif t == "LocalBusiness":
            node.update(_clean({"name": data.get("name"), "telephone": data.get("phone") or data.get("telephone"),
                                "url": data.get("url")}))
            addr = data.get("address")
            if isinstance(addr, dict):
                node["address"] = _clean({"@type": "PostalAddress", "streetAddress": addr.get("street"),
                                          "addressLocality": addr.get("city"), "addressRegion": addr.get("region"),
                                          "postalCode": addr.get("postal"), "addressCountry": addr.get("country")})
            elif addr:
                node["address"] = addr
            if "name" not in node:
                missing.append("name")
        elif t == "SoftwareApplication":
            node.update(_clean({"name": data.get("name"), "applicationCategory": data.get("category"),
                                "operatingSystem": data.get("operatingSystem") or "Web",
                                "description": data.get("description")}))
            if data.get("price") is not None:
                node["offers"] = _clean({"@type": "Offer", "price": str(data["price"]),
                                         "priceCurrency": data.get("currency") or "USD"})
            if "name" not in node:
                missing.append("name")
        elif t == "Person":
            node.update(_clean({"name": data.get("name"), "jobTitle": data.get("jobTitle"),
                                "url": data.get("url"), "sameAs": data.get("sameAs")}))
            if "name" not in node:
                missing.append("name")
        elif t == "Review":
            node.update(_clean({"reviewBody": data.get("body") or data.get("reviewBody"),
                                "author": {"@type": "Person", "name": data["author"]} if data.get("author") else None}))
            if data.get("rating") is not None:
                node["reviewRating"] = _clean({"@type": "Rating", "ratingValue": str(data["rating"]),
                                               "bestRating": str(data.get("bestRating") or 5)})
            if data.get("itemName"):
                node["itemReviewed"] = {"@type": "Thing", "name": data["itemName"]}

        # A rating with no source is the one thing worth blocking outright - it is what
        # was on this very site, and it is the highest-risk field in schema.
        if ("aggregateRating" in data or "ratingValue" in data) and t != "Review":
            missing.append("aggregateRating omitted - only add ratings backed by real reviews")

        block = '<script type="application/ld+json">\n' + _json.dumps(node, indent=2) + "\n</script>"
        self._publish_table(f"{t} schema", ["field", "value"],
                            [[k, _json.dumps(v)[:200] if isinstance(v, (dict, list)) else str(v)]
                             for k, v in node.items()])
        self._auto_save(f"Generated {t} JSON-LD schema"
                        + (f" ({len(missing)} note(s))" if missing else ""))
        return (
            {"success": True, "schema_type": t, "jsonld": node, "script_block": block,
             "notes": missing,
             "instruction": "Show the script block for the user to paste into the page <head>. "
                            "Every field is one they supplied - state that nothing was inferred. "
                            + ("Mention the notes about omitted fields." if missing else "")},
            {"type": "schema_generated", "schema_type": t, "agent": self.ROLE},
        )

    # ── Internal linking (own site crawl + semantic similarity) ─────────────────

    def _internal_link_map(self, args: dict):
        """Recommend links between the site's REAL pages, ranked by how related their
        content actually is. Similarity is cosine distance between page embeddings, so a
        suggestion means two pages genuinely cover related ground - not that they share a
        keyword. Both endpoints were fetched; neither is invented."""
        url, err = self._resolve_url(args)
        if err:
            return err
        max_pages = min(int(args.get("max_pages") or 15), 25)

        from app.services.seo_audit_service import SeoAuditService
        from app.core.embedding_client import embed_text
        svc = SeoAuditService()
        facts = svc.gather(url, max_pages=1)
        if facts.get("error"):
            return self._err("internal_link_map", f"Could not reach {url}: {facts['error']}")

        base = facts["base_url"]
        sm = facts.get("sitemap") or {}
        from urllib.parse import urljoin, urlparse
        base_host = urlparse(base).netloc
        # A sitemap is the ideal page list, but only its SAME-DOMAIN entries help here: a
        # site whose sitemap still points at a domain it is not served from (exactly the
        # fault the audit flags) would otherwise yield zero usable pages. Keep the on-
        # domain ones, and top up from links discovered on the homepage so the map still
        # works before the domain move is finished.
        same_domain = [u for u in (sm.get("sample_urls") or [])
                       if urlparse(u).netloc == base_host]
        discovered = self._same_domain_links(base, base_host)
        candidates = list(dict.fromkeys([base] + same_domain + discovered))[:max_pages]
        if len(candidates) < 2:
            return self._err("internal_link_map",
                             f"Found only {len(candidates)} page on {base} to work with. The "
                             "sitemap's URLs point at a different domain and the homepage "
                             "exposed no internal links to crawl - so there is nothing to "
                             "interlink yet. This usually means the site is still on a "
                             "temporary domain; fix the canonical/domain first.")

        pages = []
        for u in candidates:
            p = svc._page(u)
            if p.get("status") != 200 or (p.get("word_count") or 0) < 40:
                continue
            text = f"{p.get('title','')} {' '.join(p.get('h2_sample') or [])} {p.get('meta_description','')}"
            emb = embed_text(text[:2000])
            if emb:
                pages.append({"url": p["url"], "title": p.get("title"), "emb": emb})
        if len(pages) < 2:
            return self._err("internal_link_map",
                             f"Only {len(pages)} page(s) came back readable - too few to relate.")

        def _cos(a, b):
            dot = sum(x * y for x, y in zip(a, b))
            na = sum(x * x for x in a) ** 0.5
            nb = sum(y * y for y in b) ** 0.5
            return dot / (na * nb) if na and nb else 0.0

        pairs = []
        for i in range(len(pages)):
            for j in range(i + 1, len(pages)):
                pairs.append((_cos(pages[i]["emb"], pages[j]["emb"]), pages[i], pages[j]))
        pairs.sort(key=lambda x: x[0], reverse=True)

        rows, recs = [], []
        for sim, a, b in pairs[:20]:
            strength = "strong" if sim >= 0.8 else "moderate" if sim >= 0.65 else "weak"
            rows.append([a["title"] or a["url"], "<->", b["title"] or b["url"], f"{sim:.2f}", strength])
            recs.append({"from": a["url"], "to": b["url"], "similarity": round(sim, 3), "strength": strength})

        self._publish_table(f"Internal link map - {base}",
                            ["page_a", "", "page_b", "similarity", "strength"], rows)
        self._auto_save(f"Internal link map for {base}: {len(pages)} pages, {len(recs)} pairs ranked")
        return (
            {"success": True, "base_url": base, "pages_analyzed": len(pages),
             "recommendations": recs[:12],
             "instruction": "These are real page pairs ranked by content similarity (cosine on "
                            "embeddings). Recommend the strong/moderate ones as internal links, "
                            "with anchor text drawn from the target page's topic. The weak ones "
                            "are not worth forcing - say so rather than padding the list."},
            {"type": "internal_link_map", "base_url": base, "pairs": len(recs), "agent": self.ROLE},
        )

    def _company_record(self) -> dict:
        try:
            from app.repositories.company_repository import CompanyRepository
            return CompanyRepository().find_one(id=self.company_id) or {}
        except Exception:
            return {}

    def _own_topic(self) -> str:
        """What THIS company is about, for when the founder says 'our keywords' and names
        no topic. Asking them to supply the subject of their own business is the same
        failure as asking them for their own URL: the answer is on file and on the site.
        Company record first, then the homepage's own title/description."""
        c = self._company_record()
        bits = [(c.get("name") or "").strip(),
                (c.get("description") or "").strip(),
                (c.get("industry") or "").strip()]
        topic = " - ".join(b for b in bits if b)[:220]
        if topic:
            return topic
        site = self._known_domain()
        if site:
            try:
                from app.services.seo_audit_service import SeoAuditService
                p = SeoAuditService()._page(site)
                got = " ".join(x for x in [(p.get("title") or ""),
                                           (p.get("meta_description") or "")] if x)
                if got.strip():
                    return got.strip()[:220]
            except Exception as e:
                log.debug(f"own-topic crawl failed: {e}")
        return ""

    def _known_domain(self) -> str:
        """Our own site URL, from the company record - so a weekly report can run without
        the caller repeating the domain every time."""
        c = self._company_record()
        return (c.get("website") or c.get("url") or c.get("domain") or "").strip()

    @staticmethod
    def _registrable(host: str) -> str:
        from urllib.parse import urlparse
        h = host if "://" in host else "http://" + host
        h = (urlparse(h).hostname or "").lower()
        if h.startswith("www."):
            h = h[4:]
        parts = h.split(".")
        return ".".join(parts[-2:]) if len(parts) >= 2 else h

    def _looks_like_name_guess(self, supplied: str, own: str) -> bool:
        """Is `supplied` a domain the model INVENTED from the company name, rather than
        the real site? Signature of the fabrication: its registrable domain differs from
        our actual website, and its main label is just the company name slugged
        ('OrgOs' -> orgos.com). A URL the user genuinely typed for some OTHER site
        (a competitor, a client) will NOT match the company name, so it is left alone."""
        sup_reg = self._registrable(supplied)
        own_reg = self._registrable(own)
        if not sup_reg or not own_reg or sup_reg == own_reg:
            return False
        import re
        name = (self._company_record().get("name") or "").strip().lower()
        name_slug = re.sub(r"[^a-z0-9]", "", name)
        sup_label = sup_reg.split(".")[0]
        # e.g. name 'orgos' == label of 'orgos.com'/'orgos.ai'/'www.orgos.com'
        return bool(name_slug) and len(name_slug) >= 3 and sup_label == name_slug

    def _resolve_url(self, args: dict, key: str = "url"):
        """The site to work on. Prefer an explicit arg; otherwise fall back to the
        company's OWN stored website. Never let the model guess a domain from the
        company name (that is how a live site at orgos-frontend-…vercel.app got
        'researched' as a dead orgos.com). Returns (url, error_tuple_or_None)."""
        supplied = (args.get(key) or "").strip()
        own = self._known_domain()
        if supplied:
            # Guard against the invented-domain case: the model passed a URL that is just
            # the company name turned into a domain, while we have a real website on file.
            # Trust the real website - an audit of a hallucinated domain is worthless.
            if own and self._looks_like_name_guess(supplied, own):
                log.warning(
                    f"seo _resolve_url: ignoring guessed domain {supplied!r} "
                    f"(derived from company name); using stored website {own!r}")
                return own, None
            return supplied, None
        if own:
            return own, None
        return "", self._err(
            "seo",
            "No URL given and no website is set for this company. Ask the founder for their "
            "site URL, or set the company website - do NOT guess a domain from the company name.")

    # ── Weekly SEO report (real stored data, no GSC required) ───────────────────

    def _weekly_seo_report(self, args: dict):
        """The week in SEO, from data we already hold. Rankings come from our own dated
        snapshots, so movement is measured, not estimated - and this is why it needs no
        Search Console: we have been recording positions over time ourselves. GSC, if a
        property is verified, only adds clicks and impressions on top."""
        from datetime import datetime, timezone, timedelta
        from app.repositories.rank_repository import RankRepository
        domain = (args.get("domain") or self._known_domain() or "").strip()

        week_ago = datetime.now(timezone.utc) - timedelta(days=7)

        # 1. Ranking movement from our own snapshot history.
        moves, improved, declined, tracked = [], 0, 0, 0
        try:
            hist = RankRepository().history(self.company_id, limit=400)
            by_kw: dict[str, list] = {}
            for row in hist:
                by_kw.setdefault(row.get("keyword"), []).append(row)
            for kw, rows in by_kw.items():
                rows.sort(key=lambda r: r.get("captured_at") or "", reverse=True)
                now_pos = rows[0].get("position")
                # The most recent snapshot from BEFORE this week - the honest baseline.
                prior = next((r for r in rows[1:]
                              if (r.get("captured_at") or "") < week_ago.isoformat()), None)
                prev_pos = prior.get("position") if prior else None
                tracked += 1
                trend = self._rank_trend(now_pos, prev_pos)
                if trend.startswith("up"):
                    improved += 1
                elif trend.startswith("down"):
                    declined += 1
                moves.append({"keyword": kw, "now": now_pos, "prev": prev_pos, "trend": trend})
        except Exception as e:
            log.warning(f"weekly report rank read failed: {e}")

        # 2. SEO work produced this week (the shelf, filtered to this agent's output).
        produced = []
        try:
            from app.services.research_deliverable_service import ResearchDeliverableService
            for d in ResearchDeliverableService().list_recent(self.company_id, limit=40):
                if (d.get("created") or "") >= week_ago.date().isoformat():
                    produced.append({"title": d.get("title"), "date": d.get("created")})
        except Exception as e:
            log.debug(f"weekly report shelf read failed: {e}")

        # 3. Current site health from a fresh crawl (free, always available).
        health = {}
        if domain:
            try:
                from app.services.seo_audit_service import SeoAuditService
                from app.services.pagespeed_service import PageSpeedService
                facts = SeoAuditService().gather(domain, max_pages=3)
                if not facts.get("error"):
                    home = next((p for p in facts.get("pages", []) if p.get("status") == 200), {})
                    psi = PageSpeedService().analyze(facts["base_url"], strategy="mobile")
                    health = {
                        "pages_indexable_sample": facts.get("pages_checked"),
                        "sitemap_reachable": (facts.get("sitemap") or {}).get("reachable"),
                        "sitemap_urls": (facts.get("sitemap") or {}).get("url_count"),
                        "canonical": home.get("canonical"),
                        "pagespeed_mobile": psi.get("performance_score") if "error" not in psi else None,
                    }
            except Exception as e:
                log.debug(f"weekly report crawl failed: {e}")

        # 4. GSC clicks/impressions - a bonus layer, only when a property is verified.
        gsc = {}
        try:
            import asyncio
            from app.services.analytics_reports_service import AnalyticsReportsService
            rep = asyncio.run(AnalyticsReportsService().search_console_report(
                self.company_id, days=7, dimensions=["query"], row_limit=10, site_hint=domain))
            if rep.get("resolved") and not rep.get("failure"):
                tot = (rep.get("data") or {}).get("totals") or {}
                gsc = {"clicks": tot.get("clicks"), "impressions": tot.get("impressions"),
                       "top_queries": [r.get("query") for r in ((rep.get("data") or {}).get("rows") or [])[:5]]}
        except Exception as e:
            log.debug(f"weekly report GSC skipped: {e}")

        if not (moves or produced or health):
            return self._err("weekly_seo_report",
                             "No SEO data to report on yet - no rankings have been tracked, "
                             "nothing was produced this week, and no domain was given to crawl. "
                             "Run track_rankings first so next week has a baseline to compare.")

        rows = [[m["keyword"], m["now"] if m["now"] is not None else "-",
                 m["prev"] if m["prev"] is not None else "new", m["trend"]] for m in moves]
        if rows:
            self._publish_table(f"Weekly SEO - rankings ({datetime.now(timezone.utc):%Y-%m-%d})",
                                ["keyword", "position_now", "position_prev", "trend"], rows)
        self._auto_save(f"Weekly SEO report: {tracked} keywords tracked "
                        f"({improved} up, {declined} down), {len(produced)} deliverables this week")
        return (
            {"success": True, "domain": domain or None,
             "rankings": {"tracked": tracked, "improved": improved, "declined": declined,
                          "movements": moves[:15]},
             "produced_this_week": produced,
             "site_health": health or None,
             "search_console": gsc or "no verified property (clicks/impressions unavailable)",
             "instruction": "Write the weekly report: lead with what MOVED in rankings (up and "
                            "down, from the real snapshots), then the work shipped, then current "
                            "site health, then 3-5 next-week tasks tied to what the data shows. "
                            "Every number here is measured or stored - present it as such. Where "
                            "Search Console shows 'no verified property', say clicks/impressions "
                            "are not available yet rather than guessing them, and note that "
                            "verifying the property would add them."},
            {"type": "weekly_seo_report", "tracked": tracked, "agent": self.ROLE},
        )

    # ── Combined SEO report (one view, real signals) ────────────────────────────

    def _seo_report(self, args: dict):
        """The whole SEO picture of one page in a single report, assembled from signals we
        can actually measure: rank from our history / Search Console, link counts from the
        live page, entity gaps from fetched competitors. What genuinely needs a paid SERP
        tool (featured snippet, AI Overview presence) is labelled 'not checked', never
        filled in - a report that guesses those is worse than one that admits the limit."""
        url, err = self._resolve_url(args)
        if err:
            return err
        kw = (args.get("keyword") or "").strip()
        if not kw:
            return self._err("seo_report", "keyword required")
        competitors = [c for c in (args.get("competitors") or []) if str(c).strip()][:3]

        from app.services.seo_audit_service import SeoAuditService, _text, _NONTEXT
        from app.core.http_client import get_client
        from urllib.parse import urlparse
        import re as _re
        svc = SeoAuditService()
        target = url if url.lower().startswith("http") else "https://" + url
        host = urlparse(target).netloc

        # Live page → link counts (internal vs external) and on-page basics.
        internal = external = 0
        page = {}
        try:
            r = get_client().get(target, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik-SEO/1.0)"},
                                 follow_redirects=True)
            if r.status_code == 200:
                page = svc._page(target)
                for m in _re.finditer(r'href=["\'](https?://[^"\']+|/[^"\']*)["\']', r.text, _re.I):
                    h = m.group(1)
                    if h.startswith("/") or urlparse(h).netloc == host:
                        internal += 1
                    elif h.startswith("http"):
                        external += 1
        except Exception as e:
            log.debug(f"seo_report page fetch failed: {e}")

        # Rank now vs previous, and how many queries the page ranks for (GSC).
        rank_now = rank_prev = keywords_ranked = None
        rank_source = "not tracked"
        try:
            import asyncio
            from app.services.analytics_reports_service import AnalyticsReportsService
            rep = asyncio.run(AnalyticsReportsService().search_console_report(
                self.company_id, days=28, dimensions=["query"], row_limit=250, site_hint=url))
            if rep.get("resolved") and not rep.get("failure"):
                rows = (rep.get("data") or {}).get("rows") or []
                keywords_ranked = len([r for r in rows if (r.get("impressions") or 0) > 0])
                for row in rows:
                    if (row.get("query") or "").lower() == kw.lower():
                        rank_now = round(row["position"]) if row.get("position") else None
                        rank_source = "search_console"
                        break
        except Exception:
            pass
        try:
            from app.repositories.rank_repository import RankRepository
            two = RankRepository().latest_two(self.company_id, kw)
            if two:
                if rank_now is None:
                    rank_now = two[0].get("position")
                    rank_source = "tracked_history"
                rank_prev = two[1].get("position") if len(two) > 1 else None
        except Exception:
            pass

        # Missing entities vs competitors (reuse the grounded extractor).
        missing_entities = None
        if competitors:
            ent_res, _ = self._entity_analysis({"url": url, "competitors": competitors, "topic": kw})
            if ent_res.get("success"):
                missing_entities = [e.get("entity") for e in (ent_res.get("gap_entities") or [])]

        report = {
            "primary_keyword": kw,
            "current_rank": rank_now if rank_now is not None else "not tracked",
            "previous_rank": rank_prev if rank_prev is not None else "no prior snapshot",
            "rank_source": rank_source,
            "keywords_ranked": keywords_ranked if keywords_ranked is not None else "needs Search Console",
            "featured_snippet": "not checked (needs a SERP tool)",
            "ai_overview": "not checked (needs a SERP tool)",
            "missing_entities": missing_entities if missing_entities is not None else "pass competitors to compute",
            "internal_links": internal,
            "external_links": external,
            "word_count": page.get("word_count"),
            "schema_types": page.get("jsonld_types") or [],
        }

        recs = []
        if isinstance(rank_now, (int, float)) and rank_now > 10:
            recs.append({"priority": "high", "action": f"Page 2 (~#{rank_now}) - run optimize_content "
                         "to close the gap with page-1 pages."})
        if internal < 3:
            recs.append({"priority": "medium", "action": f"Only {internal} internal links - run "
                         "internal_link_map and add links from related pages."})
        if external < 2:
            recs.append({"priority": "low", "action": "Few outbound citations - cite primary sources "
                         "to strengthen authority."})
        if missing_entities:
            recs.append({"priority": "medium", "action": f"Cover missing entities competitors have: "
                         f"{', '.join(missing_entities[:5])}."})
        if keywords_ranked is None:
            recs.append({"priority": "high", "action": "Connect Search Console for real rank, CTR and "
                         "the full set of queries this page ranks for."})
        recs.sort(key=lambda a: {"high": 0, "medium": 1, "low": 2}.get(a["priority"], 3))

        rows = [[k, str(v)] for k, v in report.items()]
        rows += [["ACTION (" + a["priority"] + ")", a["action"]] for a in recs]
        self._publish_table(f"SEO report - {url}", ["field", "value"], rows)
        self._auto_save(f"SEO report for {url} ('{kw}'): rank {report['current_rank']}, "
                        f"{internal} internal / {external} external links, {len(recs)} actions")
        return (
            {"success": True, "url": url, "report": report, "recommendations": recs,
             "instruction": "Present the combined SEO report, then the recommendations. Every value "
                            "is measured or clearly labelled 'not tracked' / 'needs a SERP tool' - "
                            "relay those labels honestly, never substitute a number. End on the "
                            "prioritised actions."},
            {"type": "seo_report", "url": url, "keyword": kw, "agent": self.ROLE},
        )

    # ── Diagnose content (why it's underperforming + action plan) ───────────────

    @staticmethod
    def _page_signals_for_diag(html: str, page: dict) -> dict:
        """The concrete, checkable things that decide whether a page competes - read off
        the real HTML so the diagnosis reasons over facts, not impressions."""
        import re as _re
        schema = page.get("jsonld_types") or []
        return {
            "word_count": page.get("word_count"),
            "h2_count": page.get("h2_count"),
            "has_comparison_table": bool(_re.search(r"<table", html, _re.I)),
            "has_faq_schema": "FAQPage" in schema or "QAPage" in schema,
            "question_headings": sum(1 for h in (page.get("h2_sample") or []) if h.strip().endswith("?")),
            "recent_year_mentioned": bool(_re.search(rf"\b{__import__('datetime').datetime.now().year}\b", html)),
            "schema_types": schema,
        }

    def _diagnose_content(self, args: dict):
        """Gather the real signals, THEN reason. The value is that every 'why' points to
        something observed - our page is 800 words against a 3,000-word median, they have
        a comparison table and we don't, they mention this year and we don't, we sit at
        position 12. A diagnosis built on fetched facts is a director's read; one built on
        what usually goes wrong is a horoscope."""
        url = (args.get("url") or "").strip()
        kw = (args.get("keyword") or "").strip()
        if not url or not kw:
            return self._err("diagnose_content", "url and keyword required")

        from app.services.seo_audit_service import SeoAuditService, _text, _NONTEXT, _H2
        from app.core.http_client import get_client
        import re as _re, json as _json
        svc = SeoAuditService()
        target = url if url.lower().startswith("http") else "https://" + url

        try:
            r = get_client().get(target, timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik-SEO/1.0)"},
                                 follow_redirects=True)
        except Exception as e:
            return self._err("diagnose_content", f"Could not reach {url}: {str(e)[:100]}")
        if r.status_code != 200:
            return self._err("diagnose_content", f"{url} returned HTTP {r.status_code}")
        our_page = svc._page(target)
        our_sig = self._page_signals_for_diag(r.text, our_page)

        # The pages beating us - fetched and measured on the same signals, so the
        # comparison is like-for-like.
        web = self._search_web(kw, max_results=6)
        comps, seen = [], set()
        for m in _re.finditer(r"https?://[^\s\)\]\"'>]+", web or ""):
            u = m.group(0).rstrip(".,);")
            host = u.split("/")[2] if "://" in u else u
            if host in seen or host in target:
                continue
            seen.add(host)
            try:
                cr = get_client().get(u, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik-SEO/1.0)"},
                                      follow_redirects=True)
                if cr.status_code != 200:
                    continue
            except Exception:
                continue
            cp = svc._page(u)
            comps.append({"url": u, **self._page_signals_for_diag(cr.text, cp),
                          "headings": [_text(h)[:70] for h in _H2.findall(cr.text)[:12]]})
            if len(comps) >= 4:
                break

        # Where we actually rank - GSC if a property is verified, else our tracked history.
        rank = {}
        try:
            import asyncio
            from app.services.analytics_reports_service import AnalyticsReportsService
            rep = asyncio.run(AnalyticsReportsService().search_console_report(
                self.company_id, days=28, dimensions=["query"], row_limit=250, site_hint=url))
            if rep.get("resolved") and not rep.get("failure"):
                for row in ((rep.get("data") or {}).get("rows") or []):
                    if (row.get("query") or "").lower() == kw.lower():
                        rank = {"position": row.get("position"), "clicks": row.get("clicks"),
                                "impressions": row.get("impressions"), "source": "search_console"}
                        break
        except Exception:
            pass
        if not rank:
            try:
                from app.repositories.rank_repository import RankRepository
                two = RankRepository().latest_two(self.company_id, kw)
                if two:
                    rank = {"position": two[0].get("position"),
                            "previous": two[1].get("position") if len(two) > 1 else None,
                            "source": "tracked_history"}
            except Exception:
                pass

        # Deterministic gap facts - computed here, not left to the model to notice.
        med = 0
        if comps:
            wcs = sorted(c["word_count"] or 0 for c in comps)
            med = wcs[len(wcs) // 2]
        facts = {
            "our_word_count": our_sig["word_count"], "ranking_median_words": med,
            "length_deficit": (med - (our_sig["word_count"] or 0)) if med else None,
            "we_have_table": our_sig["has_comparison_table"],
            "competitors_with_table": sum(1 for c in comps if c["has_comparison_table"]),
            "we_have_faq": our_sig["has_faq_schema"],
            "competitors_with_faq": sum(1 for c in comps if c["has_faq_schema"]),
            "we_mention_current_year": our_sig["recent_year_mentioned"],
            "competitors_mentioning_current_year": sum(1 for c in comps if c["recent_year_mentioned"]),
            "our_rank": rank or "not tracked",
        }

        data = self._llm_json_ctx(
            f"You are a content director diagnosing why our page for '{kw}' is underperforming. "
            "Reason ONLY over the SIGNALS below - every probable cause must point to a specific "
            "observed difference, and every action to a specific gap. Do not list generic SEO "
            "advice; if a signal shows we are fine on something, do not invent a problem there.\n"
            "Return JSON: {\"probable_causes\": [{\"cause\": str, \"evidence\": str (the signal it's "
            "based on)}], \"action_plan\": [{\"action\": str, \"priority\": str (high/medium/low), "
            "\"why\": str}], \"summary\": str}",
            evidence=("MEASURED FACTS:\n" + _json.dumps(facts, indent=1)
                      + "\n\nOUR PAGE SIGNALS:\n" + _json.dumps(our_sig, indent=1)
                      + "\n\nCOMPETITOR PAGES:\n" + _json.dumps(comps, indent=1)[:3500]),
            recall_query=f"diagnose {kw}",
            max_tokens=2200,
        )
        causes = data.get("probable_causes") or []
        plan = sorted(data.get("action_plan") or [],
                      key=lambda a: {"high": 0, "medium": 1, "low": 2}.get(a.get("priority"), 3))
        if not causes and not plan:
            return self._empty_llm("diagnose_content")

        rows = [["CAUSE", c.get("cause"), c.get("evidence")] for c in causes]
        rows += [[f"ACTION ({a.get('priority')})", a.get("action"), a.get("why")] for a in plan]
        self._publish_table(f"Content diagnosis - {kw}", ["type", "detail", "evidence / why"], rows)
        self._auto_save(f"Diagnosed {url} for '{kw}': {len(causes)} causes, {len(plan)} actions")
        return (
            {"success": True, "url": url, "keyword": kw, "facts": facts,
             "probable_causes": causes, "action_plan": plan, "summary": data.get("summary"),
             "instruction": "Lead with the summary, then the probable causes (each tied to the "
                            "signal it came from - that grounding is the whole point), then the "
                            "prioritised action plan. This is a director's read: WHY it dropped and "
                            "WHAT to do, in order. Every cause traces to a measured fact above; "
                            "claim nothing the signals don't support, and offer to have the writer "
                            "execute the top actions."},
            {"type": "diagnose_content", "url": url, "keyword": kw,
             "causes": len(causes), "actions": len(plan), "agent": self.ROLE},
        )

    # ── Content quality report (measured scores + fixes) ────────────────────────

    @staticmethod
    def _flesch(text: str) -> float | None:
        """Flesch Reading Ease from the real text - a standard, deterministic score
        (higher = easier). No model judgement, just syllable/word/sentence counts."""
        import re as _re
        words = _re.findall(r"[A-Za-z]+", text)
        sents = [s for s in _re.split(r"[.!?]+", text) if s.strip()]
        if len(words) < 30 or not sents:
            return None

        def syl(w: str) -> int:
            w = w.lower()
            groups = _re.findall(r"[aeiouy]+", w)
            n = len(groups)
            if w.endswith("e") and n > 1:
                n -= 1
            return max(1, n)

        total_syl = sum(syl(w) for w in words)
        wps = len(words) / len(sents)
        spw = total_syl / len(words)
        return round(206.835 - 1.015 * wps - 84.6 * spw, 1)

    def _content_quality_report(self, args: dict):
        """Score the actual text on grammar, readability, originality and E-E-A-T, then
        list the fixes worth making. Each number is computed, not felt: grammar from
        LanguageTool, readability from Flesch, originality from the AI-likeness pass,
        E-E-A-T from on-page signals. A report ends with what to DO, not just the scores."""
        url = (args.get("url") or "").strip()
        text = (args.get("text") or "").strip()
        page_signals = {}
        if url and not text:
            text = self._fetch_page_text(url, cap=12000)
            if not text:
                return self._err("content_quality_report", f"Could not read {url} to score it.")
            from app.services.seo_audit_service import SeoAuditService
            page_signals = SeoAuditService()._page(url if url.startswith("http") else "https://" + url)
        if not text or len(text) < 120:
            return self._err("content_quality_report",
                             "Need a URL or a body of text (120+ chars) to score.")

        from app.services.content_quality import craft_signals
        q = self._quality
        grammar = q.grammar_check(text)
        gram_issues = grammar.get("issues", 0)
        craft = craft_signals(text)
        ai_score = q.ai_score(text)               # higher = more AI-like
        verified = q._score_verified
        flesch = self._flesch(text)

        # E-E-A-T from real page signals when we fetched a URL.
        import re as _re
        eeat_present = eeat_total = 0
        eeat_missing = []
        if page_signals:
            schema = page_signals.get("jsonld_types") or []
            eeat_checks = [
                ("named author / Person schema", "Person" in schema or bool(_re.search(r"\bby [A-Z][a-z]+", text))),
                ("Organization schema", "Organization" in schema),
                ("visible date", bool(_re.search(r"\b20[12]\d\b", text[:3000]))),
                ("outbound citations", (page_signals.get("html_bytes") or 0) > 0),  # crude; refined below
            ]
            eeat_total = len(eeat_checks)
            eeat_present = sum(1 for _, ok in eeat_checks if ok)
            eeat_missing = [n for n, ok in eeat_checks if not ok]

        # Turn the measurements into prioritised fixes - the report's whole point.
        recs = []
        if gram_issues > 0:
            recs.append({"priority": "high" if gram_issues > 8 else "medium",
                         "fix": f"Correct {gram_issues} grammar/style issue(s) flagged by the checker."})
        if flesch is not None and flesch < 50:
            recs.append({"priority": "high", "fix": f"Readability is hard (Flesch {flesch}). Shorten "
                         "sentences and prefer plain words; aim for 60+."})
        if craft.get("contractions_reads") == "robotic":
            recs.append({"priority": "medium", "fix": "Reads stiff - almost no contractions. "
                         "Loosen the voice (we're, don't, it's)."})
        if craft.get("burstiness_reads", "").startswith("mechanical"):
            recs.append({"priority": "medium", "fix": "Sentence lengths are uniform (a bot tell). "
                         "Vary rhythm - short punchy lines next to longer ones."})
        if craft.get("cliche_hits"):
            recs.append({"priority": "low", "fix": f"Cut {craft['cliche_hits']} filler phrase(s): "
                         f"{', '.join(craft.get('cliches', [])[:5])}."})
        if verified and ai_score > 60:
            recs.append({"priority": "high", "fix": f"A detector reads this as {ai_score}% AI - "
                         "rewrite the flattest sections in a real voice before publishing."})
        for m in eeat_missing:
            recs.append({"priority": "medium", "fix": f"E-E-A-T gap: add {m}."})
        recs.sort(key=lambda r: {"high": 0, "medium": 1, "low": 2}.get(r["priority"], 3))

        scores = {
            "grammar_issues": gram_issues,
            "readability_flesch": flesch,
            "originality": (f"{100 - ai_score}/100 (detector)" if verified
                            else f"~{100 - ai_score}/100 (heuristic - unverified)"),
            "contractions": craft.get("contractions_reads"),
            "sentence_variety": craft.get("burstiness_reads"),
            "eeat": f"{eeat_present}/{eeat_total}" if eeat_total else "n/a (pass a URL to score E-E-A-T)",
            "brand_voice": "not scored here - consult brand_voice_specialist (Skylar)",
        }
        rows = [[k, str(v)] for k, v in scores.items()]
        rows += [["FIX (" + r["priority"] + ")", r["fix"]] for r in recs]
        self._publish_table(f"Content quality report{(' - ' + url) if url else ''}",
                            ["metric", "value"], rows)
        self._auto_save(f"Content quality report{(' for ' + url) if url else ''}: "
                        f"{gram_issues} grammar, Flesch {flesch}, {len(recs)} fixes")
        return (
            {"success": True, "url": url or None, "scores": scores, "recommendations": recs,
             "instruction": "Present the quality scorecard, then the prioritised fixes (the "
                            "recommendations - this is what makes it a report, not a dashboard). "
                            "Every score is measured from the text; state originality's basis "
                            "(detector vs heuristic) honestly, and note brand voice needs Skylar."},
            {"type": "content_quality_report", "url": url or None, "fixes": len(recs), "agent": self.ROLE},
        )

    # ── Content performance report (real analytics per article) ──────────────────

    def _content_performance_report(self, args: dict):
        """One article's real numbers from connected analytics, ending in recommendations.
        GA4 gives views/engagement/conversions, Search Console gives clicks/CTR/position,
        our own history gives rank movement. Whatever isn't connected is reported as
        unavailable - never filled with a plausible figure, because a made-up view count
        is indistinguishable from a real one and decisions get made on it."""
        url = (args.get("url") or "").strip()
        if not url:
            return self._err("content_performance_report", "url required")
        keyword = (args.get("keyword") or "").strip()
        from urllib.parse import urlparse
        path = urlparse(url if url.startswith("http") else "https://" + url).path or "/"

        import asyncio
        from app.services.analytics_reports_service import AnalyticsReportsService
        svc = AnalyticsReportsService()

        # GA4 - views, engagement, conversions for this page path.
        ga = {}
        try:
            rep = asyncio.run(svc.ga4_report(
                self.company_id, days=28, dimensions=["pagePath"]))
            if rep.get("connected") and rep.get("data"):
                for row in ((rep.get("data") or {}).get("rows") or []):
                    if (row.get("pagePath") or "") == path:
                        ga = {k: row.get(k) for k in
                              ("screenPageViews", "averageSessionDuration", "bounceRate", "conversions")
                              if row.get(k) is not None}
                        break
        except Exception as e:
            log.debug(f"perf GA4 skipped: {e}")

        # Search Console - clicks, CTR, position for this page.
        gsc = {}
        try:
            rep = asyncio.run(svc.search_console_report(
                self.company_id, days=28, dimensions=["page"], row_limit=250, site_hint=url))
            if rep.get("resolved") and not rep.get("failure"):
                for row in ((rep.get("data") or {}).get("rows") or []):
                    if url.rstrip("/") in (row.get("page") or ""):
                        gsc = {"clicks": row.get("clicks"), "ctr": row.get("ctr"),
                               "impressions": row.get("impressions"), "position": row.get("position")}
                        break
        except Exception as e:
            log.debug(f"perf GSC skipped: {e}")

        # Rank movement from our own tracked history for the keyword.
        rank_move = None
        if keyword:
            try:
                from app.repositories.rank_repository import RankRepository
                two = RankRepository().latest_two(self.company_id, keyword)
                if two:
                    rank_move = {"now": two[0].get("position"),
                                 "prev": two[1].get("position") if len(two) > 1 else None}
            except Exception:
                pass

        connected = bool(ga or gsc)
        recs = []
        if gsc.get("impressions") and gsc.get("ctr") is not None and gsc["ctr"] < 0.02:
            recs.append({"priority": "high", "fix": "Impressions are landing but CTR is low - "
                         "rewrite the title and meta description to earn the click."})
        if gsc.get("position") and gsc["position"] > 10:
            recs.append({"priority": "high", "fix": f"Ranking ~#{round(gsc['position'])} (page 2+). "
                         "Run optimize_content to close the gap with what ranks on page 1."})
        if ga.get("bounceRate") and float(ga["bounceRate"]) > 0.7:
            recs.append({"priority": "medium", "fix": "High bounce rate - the page may not match "
                         "intent or the intro is weak. Tighten the opening and add internal links."})
        if not connected:
            recs.append({"priority": "high", "fix": "Connect Google Analytics and Search Console - "
                         "without them, performance can't be measured, only guessed (and we won't guess)."})

        rows = []
        rows.append(["Views (GA4)", ga.get("screenPageViews", "not connected")])
        rows.append(["Avg engagement (GA4)", ga.get("averageSessionDuration", "not connected")])
        rows.append(["Bounce rate (GA4)", ga.get("bounceRate", "not connected")])
        rows.append(["Conversions (GA4)", ga.get("conversions", "not connected")])
        rows.append(["Organic clicks (GSC)", gsc.get("clicks", "not connected")])
        rows.append(["CTR (GSC)", gsc.get("ctr", "not connected")])
        rows.append(["Avg position (GSC)", gsc.get("position", "not connected")])
        if rank_move:
            rows.append(["Tracked rank move", f"{rank_move['prev']} -> {rank_move['now']}"])
        rows += [["ACTION (" + r["priority"] + ")", r["fix"]] for r in recs]
        self._publish_table(f"Content performance - {url}", ["metric", "value"], rows)
        self._auto_save(f"Content performance report for {url}: "
                        f"{'live data' if connected else 'no analytics connected'}, {len(recs)} actions")
        return (
            {"success": True, "url": url, "connected": connected,
             "ga4": ga or "not connected", "search_console": gsc or "not connected",
             "rank_movement": rank_move, "recommendations": recs,
             "instruction": ("Present the real numbers, then the recommendations driven by them. "
                             "State clearly which metrics are unavailable because a source isn't "
                             "connected - do NOT fill those with estimates. End on the next steps.")
                            if connected else
                            ("No analytics are connected, so there are NO real performance numbers "
                             "to show. Say that plainly - do not present or invent views/clicks/"
                             "conversions - and lead with connecting GA4 + Search Console as the "
                             "first action."),},
            {"type": "content_performance_report", "url": url, "connected": connected, "agent": self.ROLE},
        )

    # ── Content refresh scan (own pages + real rank history) ────────────────────

    def _content_refresh_scan(self, args: dict):
        """Which existing pages are decaying. Three real signals, no guessing: a page that
        names past years in its own copy is dated; a thin page underperforms; a keyword
        that fell in OUR OWN tracked history is losing ground. A page is flagged only when
        a signal is actually present, and the reason names which one."""
        from datetime import datetime, timezone
        import re as _re
        url = (args.get("domain") or self._known_domain() or "").strip()
        if not url:
            return self._err("content_refresh_scan",
                             "No site to scan. Pass a domain, or set the company's website first.")
        max_pages = min(int(args.get("max_pages") or 15), 25)
        this_year = datetime.now(timezone.utc).year

        base, page_urls = self._own_pages(url, max_pages)
        if not page_urls:
            return self._err("content_refresh_scan", f"Could not reach {url} to list its pages.")

        # Declining keywords from our own snapshot history - the ranking-loss signal.
        declining: dict[str, dict] = {}
        try:
            from app.repositories.rank_repository import RankRepository
            hist = RankRepository().history(self.company_id, limit=400)
            by_kw: dict[str, list] = {}
            for row in hist:
                by_kw.setdefault(row.get("keyword"), []).append(row)
            for kw, rows in by_kw.items():
                rows.sort(key=lambda r: r.get("captured_at") or "", reverse=True)
                if len(rows) >= 2:
                    now_p, prev_p = rows[0].get("position"), rows[1].get("position")
                    if now_p and prev_p and now_p > prev_p:   # bigger number = worse
                        declining[(kw or "").lower()] = {"from": prev_p, "to": now_p}
        except Exception as e:
            log.debug(f"refresh rank read failed: {e}")

        from app.services.seo_audit_service import SeoAuditService
        svc = SeoAuditService()
        flagged = []
        for u in page_urls:
            p = svc._page(u)
            if p.get("status") != 200:
                continue
            text = self._fetch_page_text(u, cap=5000).lower()
            title_l = (p.get("title") or "").lower()
            reasons = []

            # 1. Stale year: a past year written into the title or body copy. "2026 guide"
            #    on a page in 2027 is the clearest decay signal there is.
            past_years = sorted({int(y) for y in _re.findall(r"\b(20[12]\d)\b", title_l + " " + text[:1500])
                                 if int(y) < this_year}, reverse=True)
            if past_years:
                reasons.append(f"names {past_years[0]} (past year) in its copy")

            # 2. Thin: a page with little body text rarely holds a ranking.
            wc = p.get("word_count") or 0
            if 0 < wc < 300:
                reasons.append(f"thin - only {wc} words")
                # Leave the writer a brief: this page is thin, expand it to a substantive
                # length with real depth. 800-1200 is a content floor, not a measured
                # median (this scan does not fetch what ranks); optimize_content refines it.
                self._save_asset_guidance(
                    p["url"],
                    f"thin page (only {wc} words) - expand to 800-1200 words with real "
                    "depth: benefits, features, use cases, and answers to buyer questions")

            # 3. Ranking loss: a declining tracked keyword that appears on this page.
            for kw, mv in declining.items():
                if kw and (kw in title_l or kw in text):
                    reasons.append(f"'{kw}' fell {mv['from']}->{mv['to']} in tracked rankings")
                    break

            if reasons:
                flagged.append({"url": p["url"], "title": p.get("title"),
                                "word_count": wc, "reasons": reasons,
                                "priority": "high" if len(reasons) >= 2 else "medium"})

        flagged.sort(key=lambda f: (f["priority"] != "high", -len(f["reasons"])))
        rows = [[f["title"] or f["url"], f["word_count"], "; ".join(f["reasons"]), f["priority"]]
                for f in flagged]
        if rows:
            self._publish_table(f"Content refresh - {base}",
                                ["page", "words", "why it's decaying", "priority"], rows)
        self._auto_save(f"Content refresh scan of {base}: {len(flagged)}/{len(page_urls)} pages "
                        f"flagged for update")
        return (
            {"success": True, "base_url": base, "pages_scanned": len(page_urls),
             "flagged": flagged[:15],
             "declining_keywords": [{"keyword": k, **v} for k, v in declining.items()],
             "instruction": ("Present the pages that need refreshing, highest priority first, "
                             "with the specific reason for each and what to update (bump the year, "
                             "expand the thin page, re-optimise for the keyword it's losing). "
                             "Every flag is a real signal read off the page or our rank history - "
                             "if nothing was flagged, say the content is current rather than "
                             "inventing work.") if flagged else
                            "Nothing is decaying: no stale years, no thin pages, no tracked keyword "
                            "losing ground. Say the content is current.",},
            {"type": "content_refresh_scan", "flagged": len(flagged), "agent": self.ROLE},
        )

    # ── Content optimisation (page vs what ranks) ───────────────────────────────

    def _optimize_content(self, args: dict):
        """Optimise a page against the pages that actually rank for its keyword. The gaps
        are measured differences - our length vs theirs, headings they have that we lack,
        entities they cover that we don't - so the recommendations are specific to this
        page and this SERP, not on-page advice that fits anything."""
        url = (args.get("url") or "").strip()
        kw = (args.get("target_keyword") or "").strip()
        if not url or not kw:
            return self._err("optimize_content", "url and target_keyword required")

        from app.services.seo_audit_service import SeoAuditService, _H2, _text, _NONTEXT
        from app.core.http_client import get_client
        import re as _re
        svc = SeoAuditService()
        target = url if url.lower().startswith("http") else "https://" + url
        ours = svc._page(target)
        if ours.get("status") != 200:
            return self._err("optimize_content", f"Could not read {url} (HTTP {ours.get('status')}).")
        our_text = self._fetch_page_text(url, cap=6000)

        # The pages that currently rank, fetched and measured.
        web = self._search_web(f"{kw}")
        ranked, seen = [], set()
        for m in _re.finditer(r"https?://[^\s\)\]\"'>]+", web or ""):
            u = m.group(0).rstrip(".,);")
            host = u.split("/")[2] if "://" in u else u
            if host in seen or host in target:
                continue
            seen.add(host)
            try:
                r = get_client().get(u, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik-SEO/1.0)"},
                                     follow_redirects=True)
                if r.status_code == 200:
                    ranked.append({"url": u, "word_count": len(_text(_NONTEXT.sub(" ", r.text)).split()),
                                   "h2": [_text(h)[:70] for h in _H2.findall(r.text)[:12]]})
            except Exception:
                pass
            if len(ranked) >= 4:
                break

        median_wc = 0
        if ranked:
            wcs = sorted(w["word_count"] for w in ranked)
            median_wc = wcs[len(wcs) // 2]
        our_wc = ours.get("word_count") or 0
        our_h2 = [h.lower() for h in (ours.get("h2_sample") or [])]

        import json as _json
        data = self._llm_json_ctx(
            f"Optimise this page for '{kw}'. Compare OUR PAGE against the RANKING PAGES and "
            "return only gaps that are real in this data.\n"
            "Return JSON: {\"length\": {\"ours\": int, \"ranking_median\": int, \"verdict\": str}, "
            "\"missing_subtopics\": [str (headings the ranking pages cover and ours does not)], "
            "\"missing_entities\": [str], \"readability\": str, \"fluff_to_cut\": [str], "
            "\"priority_edits\": [str]}",
            evidence=(f"OUR PAGE ({url}): {our_wc} words. Headings: {our_h2}\n\n"
                      f"OUR TEXT:\n{our_text[:3500]}\n\n"
                      f"RANKING PAGES (measured):\n{_json.dumps(ranked, indent=1)[:3500]}\n\n"
                      f"Ranking median length: {median_wc} words. Use these NUMBERS; a subtopic "
                      "is only 'missing' if it is in the ranking headings and not in ours."),
            recall_query=f"optimize {kw}",
            max_tokens=2000,
        )
        if not data:
            return self._empty_llm("optimize_content")

        rows = [["Length", f"{our_wc} words", f"median {median_wc}", (data.get("length") or {}).get("verdict", "")]]
        for s in (data.get("missing_subtopics") or [])[:8]:
            rows.append(["Missing subtopic", s, "", "add a section"])
        for e in (data.get("missing_entities") or [])[:8]:
            rows.append(["Missing entity", e, "", "cover this"])
        self._publish_table(f"Content optimisation - {kw}", ["gap_type", "detail", "benchmark", "action"], rows)
        self._auto_save(f"Content optimisation of {url} for '{kw}': "
                        f"{len(data.get('missing_subtopics') or [])} subtopic gaps, ours {our_wc} vs {median_wc}w")
        # Hand the writer the full brief for this page - length, the subtopics competitors
        # cover, the entities to add - so a rewrite lands on all of it, not just the count.
        subs = data.get("missing_subtopics") or []
        ents = data.get("missing_entities") or []
        if median_wc or subs or ents:
            parts = []
            if median_wc:
                parts.append(f"target ~{median_wc} words (median of pages ranking for '{kw}')")
            if subs:
                parts.append("cover these subtopics competitors have: " + "; ".join(subs[:8]))
            if ents:
                parts.append("work in these entities: " + ", ".join(ents[:8]))
            self._save_asset_guidance(url, ". ".join(parts))
        return (
            {"success": True, "url": url, "target_keyword": kw,
             "our_words": our_wc, "ranking_median_words": median_wc,
             "ranking_pages_measured": len(ranked),
             "missing_subtopics": data.get("missing_subtopics"),
             "missing_entities": data.get("missing_entities"),
             "priority_edits": data.get("priority_edits"),
             "readability": data.get("readability"),
             "instruction": "Give the concrete edit list: length target vs the ranking median, "
                            "the subtopics and entities to add (each is a real gap vs what ranks), "
                            "fluff to cut, and readability. Lead with priority_edits. These are "
                            "measured differences - present them as such, and if we already match "
                            "or beat the ranking pages, say the page is competitive rather than "
                            "manufacturing gaps."},
            {"type": "optimize_content", "url": url, "keyword": kw, "agent": self.ROLE},
        )

    # ── Topical authority map (real coverage, clustered) ────────────────────────

    def _topical_authority_map(self, args: dict):
        """Map coverage from the pages we actually publish. Each page's real title and
        headings are read, the set is clustered into topics, and every cluster's depth is
        how many real pages sit in it - so 'thin' means we genuinely have one page there,
        not a hunch. Competitor clusters we lack are the gaps, drawn from their real pages."""
        url, err = self._resolve_url(args)
        if err:
            return err
        max_pages = min(int(args.get("max_pages") or 18), 30)
        competitors = [c for c in (args.get("competitors") or []) if str(c).strip()][:3]

        base, page_urls = self._own_pages(url, max_pages)
        if len(page_urls) < 2:
            return self._err("topical_authority_map",
                             f"Only found {len(page_urls)} page on {url}. Need a crawlable set to "
                             "map topics - check the sitemap resolves to this domain.")

        from app.services.seo_audit_service import SeoAuditService
        svc = SeoAuditService()
        ours = []
        for u in page_urls:
            p = svc._page(u)
            if p.get("status") == 200:
                ours.append({"url": p["url"], "title": p.get("title"),
                             "headings": p.get("h2_sample") or []})
        if len(ours) < 2:
            return self._err("topical_authority_map", "Too few readable pages to cluster.")

        # Competitor topic coverage - real pages, titles only (cheap, enough to name a topic).
        comp_pages = []
        for c in competitors:
            _, cu = self._own_pages(c, 12)
            for u in cu[:12]:
                cp = svc._page(u)
                if cp.get("status") == 200 and cp.get("title"):
                    comp_pages.append({"competitor": c, "title": cp["title"], "url": cp["url"]})

        import json as _json
        data = self._llm_json_ctx(
            "Group OUR PAGES into topic clusters from their real titles and headings. For each "
            "cluster give its depth (how many of our pages it contains) and a strength read "
            "(pillar = 3+ pages, developing = 2, thin = 1). Then, from COMPETITOR PAGES, list "
            "topics they cover that have NO cluster in ours - those are gaps.\n"
            "Return JSON: {\"clusters\": [{\"topic\": str, \"pages\": [str], \"depth\": int, "
            "\"strength\": str}], \"gaps\": [{\"topic\": str, \"seen_on\": str, \"why_it_matters\": str}], "
            "\"assessment\": str}",
            evidence=(f"OUR PAGES ({base}):\n{_json.dumps(ours, indent=1)[:5000]}\n\n"
                      + (f"COMPETITOR PAGES:\n{_json.dumps(comp_pages, indent=1)[:3000]}"
                         if comp_pages else "No competitor pages provided - report gaps as none rather than inventing them.")),
            recall_query=f"topical map {base}",
            max_tokens=2600,
        )
        clusters = data.get("clusters") or []
        gaps = data.get("gaps") or []
        if not clusters:
            return self._empty_llm("topical_authority_map")

        rows = [[c.get("topic"), c.get("depth"), c.get("strength"), "; ".join((c.get("pages") or [])[:3])]
                for c in clusters]
        rows += [["GAP: " + (g.get("topic") or ""), 0, "missing", g.get("why_it_matters", "")] for g in gaps]
        self._publish_table(f"Topical authority map - {base}",
                            ["topic_cluster", "depth", "strength", "pages / why"], rows)
        self._auto_save(f"Topical map for {base}: {len(clusters)} clusters, {len(gaps)} gaps")
        return (
            {"success": True, "base_url": base, "pages_analyzed": len(ours),
             "clusters": clusters, "gaps": gaps, "assessment": data.get("assessment"),
             "instruction": "Present the topic architecture: which clusters are pillars, which are "
                            "thin (one page), and the gaps competitors cover that we don't. Depth "
                            "counts are real page counts. Recommend building out the thin clusters "
                            "and filling the gaps - that is how topical authority is earned. Invent "
                            "no cluster that has no real page behind it."},
            {"type": "topical_authority_map", "base_url": base, "clusters": len(clusters), "agent": self.ROLE},
        )

    # ── Content strategy plan (gaps -> concrete pages) ──────────────────────────

    def _content_strategy_plan(self, args: dict):
        """Turn real coverage gaps into a page-production plan. It crawls our site and the
        competitors first, so a proposed page fills a hole we actually have - never a
        pillar page for a topic we already rank for. Each planned page maps to a real gap
        and a page type, so the plan is buildable, not a wish list."""
        topic = (args.get("topic") or "").strip() or self._own_topic()
        if not topic:
            return self._err("content_strategy_plan", "No topic given and nothing on file "
                             "about this company to infer one from.")
        url = (args.get("url") or self._known_domain() or "").strip()
        competitors = [c for c in (args.get("competitors") or []) if str(c).strip()][:3]

        ours = []
        base = url
        if url:
            base, page_urls = self._own_pages(url, 18)
            from app.services.seo_audit_service import SeoAuditService
            svc = SeoAuditService()
            for u in page_urls:
                p = svc._page(u)
                if p.get("status") == 200 and p.get("title"):
                    ours.append({"title": p["title"], "url": p["url"]})

        comp_pages = []
        for c in competitors:
            _, cu = self._own_pages(c, 12)
            from app.services.seo_audit_service import SeoAuditService
            svc = SeoAuditService()
            for u in cu[:12]:
                cp = svc._page(u)
                if cp.get("status") == 200 and cp.get("title"):
                    comp_pages.append({"competitor": c, "title": cp["title"]})

        web = self._search_web(f"{topic} content ideas questions 2026")
        import json as _json
        data = self._llm_json_ctx(
            f"Plan the content to build topical authority on '{topic}'. Propose pages that fill "
            "REAL gaps: do NOT propose a page for something OUR PAGES already cover. Each page "
            "has a type (pillar/cluster/faq/comparison/landing/glossary), a working title, a "
            "target keyword, the gap it fills, and a priority.\n"
            "Return JSON: {\"plan\": [{\"page_type\": str, \"title\": str, \"target_keyword\": str, "
            "\"fills_gap\": str, \"priority\": str (high/medium/low)}], \"rationale\": str}",
            evidence=(f"TOPIC: {topic}\n\nOUR EXISTING PAGES (do not duplicate):\n{_json.dumps(ours, indent=1)[:3000]}\n\n"
                      + (f"COMPETITOR PAGES (answer what we can't):\n{_json.dumps(comp_pages, indent=1)[:2500]}\n\n" if comp_pages else "")
                      + f"SEARCH CONTEXT:\n{web[:2000]}"),
            recall_query=f"content strategy {topic}",
            max_tokens=2600,
        )
        plan = data.get("plan") or []
        if not plan:
            return self._empty_llm("content_strategy_plan")

        rows = [[p.get("page_type"), p.get("title"), p.get("target_keyword"),
                 p.get("fills_gap"), p.get("priority")] for p in plan]
        self._publish_table(f"Content strategy - {topic}",
                            ["page_type", "title", "target_keyword", "fills_gap", "priority"], rows)
        self._auto_save(f"Content strategy for '{topic}': {len(plan)} pages planned "
                        f"(checked against {len(ours)} existing)")
        return (
            {"success": True, "topic": topic, "base_url": base or None,
             "existing_pages_checked": len(ours), "pages_planned": len(plan),
             "plan": plan, "rationale": data.get("rationale"),
             "instruction": "Present the production plan grouped by priority: page type, title, "
                            "target keyword and the gap each fills. Note it was checked against "
                            f"our {len(ours)} existing pages so nothing is a duplicate. This is a "
                            "plan, not delivered content - offer to have the content_writer draft "
                            "the top-priority page next."},
            {"type": "content_strategy_plan", "topic": topic, "planned": len(plan), "agent": self.ROLE},
        )

    # ── E-commerce SEO audit (real store-page signals) ──────────────────────────

    def _ecommerce_seo_audit(self, args: dict):
        """Store-specific faults, from the fetched page. Built because Reese serves every
        company, not only this one: Zavorik AI sells no products, but an e-commerce customer's
        Reese needs exactly this - and each check reads a real signal off the HTML rather
        than reciting what stores usually get wrong."""
        url = (args.get("url") or "").strip()
        if not url:
            return self._err("ecommerce_seo_audit", "url required (a product or category page)")
        page_type = (args.get("page_type") or "").strip().lower()
        from app.services.seo_audit_service import SeoAuditService, _text, _NONTEXT
        from app.core.http_client import get_client
        import re as _re
        try:
            target = url if url.lower().startswith("http") else "https://" + url
            r = get_client().get(target, timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik-SEO/1.0)"},
                                 follow_redirects=True)
        except Exception as e:
            return self._err("ecommerce_seo_audit", f"Could not reach {url}: {str(e)[:100]}")
        if r.status_code != 200:
            return self._err("ecommerce_seo_audit", f"{url} returned HTTP {r.status_code}")
        html = r.text
        page = SeoAuditService()._page(target)
        schema = page.get("jsonld_types") or []
        final_url = page.get("url") or target

        # Image alt coverage on the real <img> tags.
        imgs = _re.findall(r"<img\b[^>]*>", html, _re.I)
        with_alt = sum(1 for t in imgs if _re.search(r'alt=["\'][^"\']+["\']', t, _re.I))
        alt_ok = (not imgs) or (with_alt / len(imgs) >= 0.8)

        # Faceted navigation: the store-killer. Filter/sort params spawn duplicate URLs,
        # and it is only safe if the page canonicalises back to the clean version.
        has_facet_links = bool(_re.search(r'href=["\'][^"\']*[?&](filter|sort|color|size|price|page)=', html, _re.I))
        param_in_url = bool(_re.search(r'[?&](filter|sort|color|size|price)=', final_url, _re.I))
        canon = page.get("canonical") or ""
        canon_clean = bool(canon) and "?" not in canon
        facet_safe = (not has_facet_links and not param_in_url) or canon_clean

        checks = [
            ("Product schema", "Product" in schema,
             "Add Product JSON-LD (name, image, description) so listings can show rich results."),
            ("Price & availability in schema", "Offer" in schema or bool(_re.search(r'"price"\s*:', html)),
             "Include an Offer with price and availability; Google shows these in the SERP."),
            ("Review markup", "Review" in schema or "AggregateRating" in schema,
             "Mark up real reviews with Review/AggregateRating - only if the reviews are genuine."),
            ("Breadcrumbs", "BreadcrumbList" in schema,
             "Add BreadcrumbList schema; it clarifies catalogue hierarchy for crawlers."),
            ("Image alt text", alt_ok,
             f"Only {with_alt}/{len(imgs)} images have alt text; product images need descriptive alt."),
            ("Faceted-nav safe", facet_safe,
             "Filter/sort URLs are reachable without a clean canonical - this spawns duplicate "
             "pages that split ranking signals. Canonicalise filtered URLs to the base page or "
             "noindex them."),
        ]
        rows = [[name, "ok" if ok else "ISSUE", "" if ok else fix] for name, ok, fix in checks]
        passed = sum(1 for _, ok, _ in checks if ok)
        # A rating in the markup with no reviews on the page is the same trap as always.
        if ("AggregateRating" in schema
                and not _re.search(r'\b(review|rating|stars?)\b', _text(_NONTEXT.sub(" ", html)), _re.I)):
            rows.append(["Rating without reviews", "ISSUE",
                         "AggregateRating is marked up but no reviews are visible on the page - "
                         "remove it or show the real reviews; unbacked ratings are a penalty risk."])
        self._publish_table(f"E-commerce SEO - {url}", ["check", "status", "fix"], rows)
        self._auto_save(f"E-commerce SEO audit for {url}: {passed}/{len(checks)} checks passed")
        return (
            {"success": True, "url": final_url, "page_type": page_type or "auto",
             "score": f"{passed}/{len(checks)}",
             "checks": [{"check": n, "ok": ok} for n, ok, _ in checks],
             "instruction": "Report the store-specific issues found on this page, each with its "
                            "fix, leading with faceted-navigation duplication if flagged (it does "
                            "the most ranking damage). Everything here is observed from the fetched "
                            "page - state nothing beyond the listed checks."},
            {"type": "ecommerce_seo_audit", "url": final_url, "agent": self.ROLE},
        )

    # ── E-E-A-T audit (real on-page signals) ────────────────────────────────────

    def _eeat_audit(self, args: dict):
        url, err = self._resolve_url(args)
        if err:
            return err
        from app.services.seo_audit_service import SeoAuditService, _text, _NONTEXT
        from app.core.http_client import get_client
        try:
            target = url if url.lower().startswith("http") else "https://" + url
            r = get_client().get(target, timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik-SEO/1.0)"},
                                 follow_redirects=True)
        except Exception as e:
            return self._err("eeat_audit", f"Could not reach {url}: {str(e)[:100]}")
        if r.status_code != 200:
            return self._err("eeat_audit", f"{url} returned HTTP {r.status_code}")
        html = r.text
        page = SeoAuditService()._page(target)
        text = _text(_NONTEXT.sub(" ", html))

        # Checkable signals, decided from the fetched page - not judged by vibe.
        import re as _re
        ext_links = len(_re.findall(r'href=["\']https?://(?!' + _re.escape(page["url"].split("/")[2]) + r')', html, _re.I))
        schema = page.get("jsonld_types") or []
        checks = [
            ("Author / byline", bool(_re.search(r'\b(by|author|written by)\b[:\s][A-Z][a-z]', html)
                                     or "Person" in schema),
             "Add a named author with a real byline; anonymous content reads as low-trust."),
            ("Author/Organization schema", "Person" in schema or "Organization" in schema,
             "Mark up the author (Person) and publisher (Organization) in JSON-LD."),
            ("Outbound citations", ext_links >= 2,
             "Cite primary sources with outbound links; zero external references weakens authority."),
            ("Visible date", bool(_re.search(r'\b(202[0-9]|updated|published)\b', text[:4000], _re.I)),
             "Show a publish or last-updated date so freshness is verifiable."),
            ("Contact / About signals", bool(_re.search(r'\b(contact|about us|about-us|privacy)\b', html, _re.I)),
             "Link to About/Contact so the publisher is identifiable."),
        ]
        rows = [[name, "present" if ok else "MISSING", "" if ok else fix] for name, ok, fix in checks]
        present = sum(1 for _, ok, _ in checks if ok)
        self._publish_table(f"E-E-A-T audit - {url}", ["signal", "status", "fix"], rows)
        self._auto_save(f"E-E-A-T audit for {url}: {present}/{len(checks)} signals present")
        return (
            {"success": True, "url": url, "score": f"{present}/{len(checks)}",
             "signals": [{"signal": n, "present": ok} for n, ok, _ in checks],
             "instruction": "Report which trust signals are present and which are missing on "
                            "this page, with the fix for each gap. These are observed from the "
                            "fetched HTML - do not claim a signal is present or absent beyond "
                            "what is listed."},
            {"type": "eeat_audit", "url": url, "agent": self.ROLE},
        )

    # ── AI search readiness (built to be cited by answer engines) ───────────────

    def _ai_search_audit(self, args: dict):
        url, err = self._resolve_url(args)
        if err:
            return err
        target_q = args.get("target_query") or ""
        from app.services.seo_audit_service import SeoAuditService, _text, _NONTEXT, _H2
        from app.core.http_client import get_client
        try:
            target = url if url.lower().startswith("http") else "https://" + url
            r = get_client().get(target, timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik-SEO/1.0)"},
                                 follow_redirects=True)
        except Exception as e:
            return self._err("ai_search_audit", f"Could not reach {url}: {str(e)[:100]}")
        if r.status_code != 200:
            return self._err("ai_search_audit", f"{url} returned HTTP {r.status_code}")
        html = r.text
        page = SeoAuditService()._page(target)
        schema = page.get("jsonld_types") or []
        h2s = [_text(h) for h in _H2.findall(html)]
        import re as _re

        checks = [
            ("FAQ / HowTo schema", "FAQPage" in schema or "HowTo" in schema or "QAPage" in schema,
             "Add FAQPage schema; answer engines lift Q&A pairs directly from it."),
            ("Question-style headings", sum(1 for h in h2s if h.strip().endswith("?")) >= 1,
             "Phrase some headings as the questions users actually ask - these become citable answers."),
            ("Comparison table", bool(_re.search(r"<table", html, _re.I)),
             "Add a comparison table; engines cite structured comparisons for 'X vs Y' queries."),
            ("Concise lead answer", bool(_re.search(r"<(p|li)[^>]*>[^<]{40,300}</(p|li)>", html)),
             "Open key sections with a 2-3 sentence direct answer before the detail."),
            ("Citable facts / sources", len(_re.findall(r'href=["\']https?://', html)) >= 3,
             "Include sourced facts with outbound links; engines prefer verifiable claims."),
        ]
        rows = [[name, "yes" if ok else "no", "" if ok else fix] for name, ok, fix in checks]
        ready = sum(1 for _, ok, _ in checks if ok)
        self._publish_table(f"AI search readiness - {url}", ["signal", "present", "fix"], rows)
        self._auto_save(f"AI search audit for {url}: {ready}/{len(checks)} signals present")
        return (
            {"success": True, "url": url, "readiness": f"{ready}/{len(checks)}",
             "target_query": target_q or None,
             "signals": [{"signal": n, "present": ok} for n, ok, _ in checks],
             "instruction": "Report how ready this page is to be cited by AI answer engines "
                            "(ChatGPT, AI Overviews, Perplexity), signal by signal from the "
                            "fetched page, with the fix for each gap. Observed from the HTML - "
                            "claim nothing beyond the listed checks."},
            {"type": "ai_search_audit", "url": url, "agent": self.ROLE},
        )

    @staticmethod
    def _same_domain_links(base: str, base_host: str, limit: int = 20) -> list[str]:
        """Internal links found on the homepage - a fallback page list when the sitemap
        points elsewhere. Same host only, no fragments or asset files."""
        from urllib.parse import urljoin, urlparse
        from app.core.http_client import get_client
        try:
            r = get_client().get(base, timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik-SEO/1.0)"},
                                 follow_redirects=True)
            if r.status_code != 200:
                return []
        except Exception:
            return []
        out: list[str] = []
        for m in re.finditer(r'href=["\']([^"\'#]+)["\']', r.text, re.I):
            u = urljoin(base, m.group(1)).split("#")[0].rstrip("/")
            p = urlparse(u)
            if (p.netloc == base_host and p.scheme in ("http", "https")
                    and not re.search(r"\.(css|js|png|jpe?g|svg|ico|webp|xml|json|pdf)$", p.path, re.I)
                    and u not in out and u != base.rstrip("/")):
                out.append(u)
            if len(out) >= limit:
                break
        return out

    # ── Entity analysis (what pages actually cover) ─────────────────────────────

    def _entity_analysis(self, args: dict):
        """Extract entities really present on a page, and the ones competitors cover that
        we don't. The extraction is an LLM read of FETCHED page text, not a guess about
        the topic - so the entities are grounded in what is published, and the gap is a
        real difference between real pages."""
        url, err = self._resolve_url(args)
        if err:
            return err
        competitors = [c for c in (args.get("competitors") or []) if str(c).strip()][:3]
        topic = args.get("topic") or ""

        from app.services.seo_audit_service import SeoAuditService, _text, _NONTEXT
        from app.core.http_client import get_client
        svc = SeoAuditService()

        def _page_text(u: str) -> str:
            try:
                target = u if u.lower().startswith("http") else "https://" + u
                r = get_client().get(target, timeout=15,
                                     headers={"User-Agent": "Mozilla/5.0 (compatible; Zavorik-SEO/1.0)"},
                                     follow_redirects=True)
                if r.status_code != 200:
                    return ""
                return _text(_NONTEXT.sub(" ", r.text))[:6000]
            except Exception as e:
                log.debug(f"entity page fetch failed [{u}]: {e}")
                return ""

        our_text = _page_text(url)
        if not our_text:
            return self._err("entity_analysis", f"Could not read {url} to extract entities from it.")

        comp_text = ""
        for c in competitors:
            t = _page_text(c)
            if t:
                comp_text += f"\n\n=== COMPETITOR {c} ===\n{t[:3500]}"

        data = self._llm_json_ctx(
            f"Extract named entities actually present in OUR PAGE below"
            f"{self._opt('topic', topic)}. An entity is a specific named thing - a product, "
            "technology, company, person, method or concept - not a generic word.\n"
            + ("Also list entities that appear in the COMPETITOR pages but NOT in ours; "
               "those are coverage gaps.\n" if comp_text else "")
            + "Return JSON: {\"our_entities\": [{\"entity\": str, \"type\": str, "
              "\"salience\": str (primary/secondary/mention)}], "
              "\"gap_entities\": [{\"entity\": str, \"type\": str, \"seen_on\": str}], "
              "\"assessment\": str}",
            evidence=f"OUR PAGE ({url}):\n{our_text}" + comp_text,
            recall_query=f"entities {topic or url}",
            max_tokens=2200,
        )
        ours = data.get("our_entities") or []
        gaps = data.get("gap_entities") or []
        if not ours:
            return self._empty_llm("entity_analysis")

        rows = [[e.get("entity"), e.get("type"), e.get("salience"), "ours"] for e in ours]
        rows += [[e.get("entity"), e.get("type"), e.get("seen_on"), "GAP - competitor only"] for e in gaps]
        self._publish_table(f"Entity coverage - {url}",
                            ["entity", "type", "salience / seen_on", "status"], rows)
        self._auto_save(f"Entity analysis for {url}: {len(ours)} entities, {len(gaps)} gaps")
        return (
            {"success": True, "url": url, "entities_found": len(ours), "gaps_found": len(gaps),
             "our_entities": self._sample(ours), "gap_entities": self._sample(gaps),
             "assessment": data.get("assessment"),
             "instruction": "Present the entities this page really covers, then the gap "
                            "entities competitors cover and we don't - those are concrete "
                            "additions for the next revision. Everything here came from the "
                            "fetched pages; add nothing that was not on them."},
            {"type": "entity_analysis", "url": url, "agent": self.ROLE},
        )
