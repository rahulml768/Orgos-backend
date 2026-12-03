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

#: How much of a title and a meta description Google usually shows before cutting it off.
_SHOWN = {"title": 60, "meta description": 160}


def _shown_text(example: str) -> str:
    """The words a suggested <title> or description would show, without its markup."""
    m = re.search(r'content="([^"]*)"', example) or re.search(r"<title>(.*?)</title>", example, re.S)
    return (m.group(1) if m else re.sub(r"<[^>]+>", "", example)).strip()


def ground_on_page(opts: list[dict], page: dict) -> list[dict]:
    """The title, meta description and H1 rows say what the page has TODAY, as measured.

    Told "Google cuts off our homepage title", the model wrote "longer than 60 characters"
    over a 55-character title it had just been shown, quoted an H1 the page does not have,
    and suggested a 61-character replacement. What the page has is counted here, not judged.
    """
    if not page or page.get("status") != 200:
        return opts
    measured = {"title": (page.get("title") or "", int(page.get("title_length") or 0)),
                "meta description": (page.get("meta_description") or "",
                                     int(page.get("meta_description_length") or 0))}
    for o in opts:
        el = " ".join(str(o.get("element") or "").lower().replace("_", " ").split())
        kind = ("meta description" if "meta" in el and "desc" in el
                else "title" if "title" in el and "og" not in el and "h1" not in el else "")
        if kind:
            text, n = measured[kind]
            cap = _SHOWN[kind]
            if not text:
                o["current_issue"] = f"The page has no {kind} today."
                continue
            fits = n <= cap
            o["current_issue"] = (f'Today: "{text}" - {n} characters. Google usually shows about '
                                  f"{cap}, so {'it fits; length is not what cuts it.' if fits else 'it gets cut off.'}")
            if fits and str(o.get("priority") or "").lower() == "high":
                o["priority"] = "low"
            shown = _shown_text(str(o.get("example") or ""))
            if len(shown) > cap:
                o["recommendation"] = (str(o.get("recommendation") or "").rstrip()
                                       + f" The example is {len(shown)} characters - over {cap}, "
                                         "shorten it before using it.")
        elif el in ("h1", "h1 heading", "h1 tag", "main heading"):
            h1 = page.get("h1_text") or ""
            count = int(page.get("h1_count") or 0)
            o["current_issue"] = (f'Today: "{h1}" ({count} H1 on the page).' if h1
                                  else "The page has no H1 today.")
    return opts


class SeoSpecialist(ContentBaseAgent):

    ROLE = "seo_specialist"

    @staticmethod
    def _audit_turn_mode(task: str) -> str | None:
        """Keep the two report levels as two user-controlled turns.

        A broad audit / SEO report request means the executive audit only. The
        implementation/deep report is a second turn and must be explicitly requested;
        "full SEO audit" does not grant permission to run every audit-shaped tool.

        Measured: "seo report for my website" matched the tool name `seo_report` (a
        keyword+rank snapshot that needs a real primary keyword) and came back with
        placeholders like "your primary keyword" / "not tracked". That ask is a site
        audit - crawl the homepage, score issues - not the combined keyword report.
        """
        text = re.sub(r"\s+", " ", (task or "").lower()).strip()
        if any(p in text for p in (
            "deep dive", "deep-dive", "show the deep", "implementation detail",
            "full implementation report",
        )):
            return "deep"
        # Narrow / other report tools - do not steal into site_audit.
        if any(p in text for p in (
            "search console", "gsc report", "weekly seo", "content performance",
            "keyword performance", "rank tracking", "track ranking",
        )):
            return None
        # An audit needs a subject, and naming a domain IS naming one. Requiring the words
        # seo/site/website/url meant "audit nucleoanalytics.com" - which says exactly what
        # is wanted - missed the gate entirely and fell through to general routing.
        subject = any(p in text for p in (
            "seo", "site", "website", "url", "my company", "our company", "our site",
            "my site", "homepage", "landing page",
        )) or bool(
            re.search(r"\b(?:https?://|www\.)|\b[a-z0-9-]+\.[a-z]{2,}\b", text)
        )
        if not subject:
            return None
        if "audit" in text:
            return "executive"
        # "SEO report" / "give me an SEO report for my website" = executive site audit.
        # The separate `seo_report` tool is for a named page + primary keyword snapshot.
        if re.search(r"\bseo\b", text) and re.search(r"\breport\b", text):
            return "executive"
        return None

    @staticmethod
    def _tool_named_in(all_tools: list, task: str) -> str | None:
        """The tool the request asks for BY NAME, read off the toolkit itself.

        This was a hand-written list of the narrow audits - "technical seo audit",
        "e-e-a-t audit", "ai search audit". It recognised them correctly and then did
        nothing with the answer: a named narrow request fell through to general scoping,
        which opens the whole audit family, and "technical seo audit karo" came back with a
        technical audit AND a full executive SEO report nobody asked for. Every tool added
        since would have had to be typed into that list to behave, and none were.

        A tool's own name is the phrase a founder uses for it - "technical_seo_audit" is
        "technical seo audit" - so the toolkit answers this question about itself, for the
        tools that exist today and the ones added tomorrow. Only an unambiguous single
        match scopes the turn: naming two tools is a request for both, and naming none
        leaves the usual routing alone.

        Exception: `seo_report` is NOT matched from the bare phrase "seo report" - that
        phrase means the executive site audit (see _audit_turn_mode). The keyword snapshot
        tool only wins when the ask is clearly that tool (e.g. "combined seo report" or
        "seo report for keyword X").
        """
        text = re.sub(r"\s+", " ", (task or "").lower())
        squashed = re.sub(r"[^a-z0-9]", "", text)
        hits = set()
        for t in all_tools:
            name = t.get("function", {}).get("name") or ""
            if len(name) < 8:                      # too short to be named unambiguously
                continue
            if name == "seo_report":
                # Bare "seo report" is the audit. Only claim this tool when disambiguated.
                if not (
                    "combined seo" in text
                    or "keyword seo report" in text
                    or re.search(r"\bseo report\b.{0,40}\bkeyword\b", text)
                    or re.search(r"\bkeyword\b.{0,40}\bseo report\b", text)
                ):
                    continue
            if name.replace("_", " ") in text or name.replace("_", "") in squashed:
                hits.add(name)
        return next(iter(hits)) if len(hits) == 1 else None

    def _scope_tools(self, all_tools: list, task: str) -> list:
        # Named narrow tools (technical_seo_audit, …) still win. Bare "seo report" does
        # NOT name-match seo_report (see _tool_named_in), so it falls through to audit mode.
        named = self._tool_named_in(all_tools, task)
        if named:
            return [t for t in all_tools if t["function"]["name"] == named]
        mode = self._audit_turn_mode(task)
        if mode:
            wanted = "site_audit" if mode == "executive" else "seo_audit_deep_dive"
            # One report level per turn. This also prevents the planner from turning a
            # single audit into technical + EEAT + AI + GSC + content-performance runs.
            return [t for t in all_tools if t["function"]["name"] == wanted]
        return super()._scope_tools(all_tools, task)

    def _force_tool_on_delegate(self) -> bool:
        return bool(self._audit_turn_mode(getattr(self, "_task", "")))

    def _specialty_brief(self) -> str:
        # `provider_connected` means a TOKEN EXISTS. It does not mean we have data.
        #
        # Search Console data is valid only when the dedicated tool returned a verified
        # property matching the requested domain in this turn. A workspace connection by
        # itself is not data, and must never leak the company's own property into a
        # third-party website audit.
        data_rule = (
            "You do NOT have real search volumes, keyword difficulty, or ranking "
            "positions unless a dedicated tool returned those values THIS TURN for a "
            "verified property matching the requested domain. A connection is not data. "
            "Your keyword strategy, clustering, "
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
                ("site_audit", "seo_audit_deep_dive", "technical_seo_audit", "eeat_audit", "ai_search_audit",
                 "ecommerce_seo_audit", "ai_visibility_scan", "ai_crawler_check"),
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
                "THE full SEO audit - starts with an EXECUTIVE report (founder glance: overall "
                "score, category scores, top critical issues, quick wins). Crawl + Google "
                "Lighthouse + technical/on-page checks. Do NOT dump the deep dive yet - after "
                "the executive report, ask if they want the Deep Dive (evidence, schema "
                "snippets, fix steps). To audit OUR OWN site, call with NO url. "
                "Use seo_audit_deep_dive when they say yes to the deep dive.",
                {
                    "url": {"type": "string", "description":
                            "Page/site to audit. OMIT to audit our own website (auto-filled)."},
                    "focus": {"type": "string", "description": "e.g. technical, on-page, both"},
                },
                [],
            ),
            tool(
                "seo_audit_deep_dive",
                "Publish the Deep Dive SEO report for a site that was JUST audited with "
                "site_audit. Use when the founder asks for deep dive / full analysis / "
                "implementation details / 'yes' after the executive report. Reuses the saved "
                "crawl - does NOT re-crawl. Pass url if known, else the latest audit for "
                "this company is used.",
                {
                    "url": {"type": "string", "description": "Site URL from the executive audit (optional)"},
                    "report_id": {"type": "string", "description": "Executive report_id if known (optional)"},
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
                "Keyword+page SEO SNAPSHOT only: a named primary keyword's current vs previous "
                "rank, how many queries the page ranks for, link counts, entity gaps. Requires a "
                "REAL primary keyword the page targets - never invent 'your primary keyword'. "
                "NOT for 'SEO report for my website/company' - that is site_audit (executive "
                "crawl + score + issues). Use this only when the founder names a keyword or asks "
                "for a combined keyword rank report on a specific page.",
                {"url": {"type": "string", "description": "Page to report on. OMIT to use our own website (auto-filled)"},
                 "keyword": {"type": "string", "description": "Real primary keyword the page targets - required"},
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
                "ai_visibility_scan",
                "Ask the AI answer engines (ChatGPT, Claude, Perplexity, Gemini, Grok, DeepSeek - "
                "whichever are connected) the questions our buyers ask, and measure whether they "
                "name us: mention rate and average list position per engine, share of voice "
                "against competitors, the sites the engines cite, and the gaps - questions where "
                "engines recommend a competitor and not us. Compares with the previous scan. "
                "The way to answer 'does ChatGPT recommend us?'.",
                {"questions": {"type": "array", "items": {"type": "string"},
                               "description": "Buyer questions to ask. OMIT to write them from what the company sells"},
                 "competitors": {"type": "array", "items": {"type": "string"},
                                 "description": "Competitor names. OMIT to use the ones on file"},
                 "count": {"type": "integer", "description": "How many questions to write when none are given (default 15, max 30)"}},
                [],
            ),
            tool(
                "ai_crawler_check",
                "Check whether AI crawlers can reach our site at all: which of GPTBot, "
                "OAI-SearchBot, ClaudeBot, PerplexityBot, Google-Extended and others robots.txt "
                "blocks, whether an llms.txt exists, and whether the homepage has any text "
                "without JavaScript (most AI crawlers do not run it).",
                {"url": {"type": "string", "description": "Site to check. OMIT to use our own website (auto-filled)"}},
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
        if name == "seo_audit_deep_dive":
            return self._seo_audit_deep_dive(args)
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
        if name == "ai_visibility_scan":
            return self._ai_visibility_scan(args)
        if name == "ai_crawler_check":
            return self._ai_crawler_check(args)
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
        manifest = self._publish_table(
            f"Keyword research - {topic}",
            ["keyword", "intent", "difficulty", vol_header, "serp_features", "cluster", "notes"],
            rows,
        )
        self._auto_save(f"Keyword research for '{topic}': {len(kws)} keywords, "
                        f"clusters={len(set(k.get('cluster','') for k in kws))}")
        instr = ("Present the full keyword table. " + self._files_line(manifest) + " " + (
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
        kw_note = ""
        _pg: dict = {}
        if page.lower().startswith(("http://", "https://")) or "." in page.split("/")[0]:
            try:
                from app.services.seo.seo_audit_service import SeoAuditService
                import json as _json
                svc = SeoAuditService()
                target = page if page.lower().startswith("http") else "https://" + page
                # The signals JSON carries counts and tags but no prose, so asked about the
                # opening paragraph, the CTA or readability the model had nothing to read and
                # answered "not detected" - which the reader takes as "the page has no CTA".
                # Absent evidence is not evidence of absence, so send the copy too and let
                # those judgements rest on the words actually on the page.
                body = self._fetch_page_text(target, cap=6000)
                _pg = svc._page(target)
                page_facts = ("\n\nTHE LIVE PAGE (fetched just now):\n"
                              + _json.dumps(_pg, indent=1)[:2500]
                              + (f"\n\nITS VISIBLE COPY:\n{body}" if body else "")
                              + "\n\nFill `current_issue` ONLY from this. Quote the value you "
                                "saw. Where it is already fine, say so instead of inventing a "
                                "fault to have something to recommend. If the copy above is "
                                "missing or truncated, say the element could not be checked - "
                                "never turn 'not visible to me' into 'absent from the page'.")
                # Settled BEFORE the prompt is written. The correction used to sit in the
                # evidence while the first line still said "targeting '<the guess>'", and a
                # direct instruction outranks a note below it - so every row still measured
                # the page against a business it is not in.
                kw, kw_note = self._resolve_target_keyword(kw, body, _pg)
            except Exception as e:
                log.warning(f"on-page fetch failed: {e}")
        if not page_facts:
            page_facts = ("\n\nThe page itself was NOT fetched (a name was given, not a "
                          "reachable URL). Leave `current_issue` as 'not inspected' on every "
                          "row and write the recommendations as targets to check against, "
                          "never as findings about what is currently wrong.")

        web = self._search_web(f"on-page SEO best practices {kw} 2026")
        # The model kept returning the three or four things most obviously wrong and
        # stopping, which reads as a spot-check rather than an audit - a reader cannot tell
        # whether the rest of the page was judged and passed or was never looked at. So the
        # unit of the checklist is the ELEMENT, not the fault: every on-page element the
        # fetched page lets you judge earns a row, including the ones that are already fine.
        data = self._llm_json_ctx(
            f"Create an on-page SEO optimization checklist for '{page}' targeting '{kw}'"
            f"{self._opt_list('secondary', secondaries[:5])}.\n"
            "Work through the WHOLE on-page surface, one row per element, not just the "
            "obvious faults: cover at minimum the title, meta description, URL, H1, heading "
            "hierarchy, opening paragraph, keyword placement and density, content depth and "
            "coverage of the query, internal links, outbound citations, image alt text, "
            "structured data, freshness signals, E-E-A-T signals, readability, and the "
            "primary CTA. An element that is already in good shape still gets a row saying "
            "so - a reader must be able to tell 'checked and fine' apart from 'not looked "
            "at'. `recommendation` states the specific change to make, not a principle; "
            "`example` is the actual rewritten text or markup for THIS page, using its real "
            "wording, not a placeholder.\n"
            "Return JSON: {\"optimizations\": [{\"element\": str, \"current_issue\": str, "
            "\"recommendation\": str, \"priority\": str (high/medium/low), \"example\": str}]}",
            evidence=web + page_facts,
            recall_query=f"on-page SEO {kw}",
            # Same reason as the brief: the page being optimised is named in the arguments,
            # so our own company context is skipped whenever it belongs to someone else.
            include_company_context=not self._is_foreign_site(page),
        )
        opts = data.get("optimizations") or []
        if not opts:
            return self._empty_llm("on_page_optimize")
        opts = ground_on_page(opts, _pg)
        measured = ({"title": _pg.get("title"), "title_length": _pg.get("title_length"),
                     "meta_description": _pg.get("meta_description"),
                     "meta_description_length": _pg.get("meta_description_length"),
                     "h1": _pg.get("h1_text")} if _pg.get("status") == 200 else {})

        # Rows where nothing needs doing come back with the field empty - and an empty JSON
        # list renders into the sheet as a literal "[]", which reads like a broken cell.
        def _cell(v):
            if isinstance(v, (list, tuple)):
                return "; ".join(str(x) for x in v if str(x).strip())
            return "" if v is None else str(v)

        rows = [[_cell(o.get("element")), _cell(o.get("current_issue")),
                 _cell(o.get("recommendation")) or "no change needed",
                 _cell(o.get("priority")), _cell(o.get("example"))] for o in opts]
        # A swapped keyword changes what the whole sheet measures, so it is the first thing
        # read - not a footnote under twenty rows written against it.
        if kw_note:
            rows.insert(0, ["Target keyword", f"Assumed, then corrected from the page",
                            kw_note, "high", ""])
        self._publish_table(
            f"On-page SEO - {kw}",
            ["element", "current_issue", "recommendation", "priority", "example"],
            rows,
        )
        self._auto_save(f"On-page optimization for '{page}' targeting '{kw}': {len(opts)} items")
        return (
            {"success": True, "page": page, "keyword": kw, "optimizations_count": len(opts),
             "optimizations": opts[:3],
             **({"measured_today": measured,
                 "measured_note": "These are the page's real values, counted just now. Quote them; "
                                  "where the founder's premise does not match (a title they think "
                                  "is cut off that fits), say so plainly before suggesting a change."}
                if measured else {}),
             **({"keyword_corrected": kw_note,
                 "instruction": "Tell the founder the keyword was assumed and corrected, "
                                "quoting the note, before presenting the table."} if kw_note else {})},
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
        from app.services.seo.pagespeed_service import PageSpeedService
        psi = PageSpeedService().analyze_both(url)
        psi_ok = "error" not in psi
        psi_evidence = ""
        if psi_ok:
            desk = psi.get("desktop") or {}
            psi_evidence = (
                f"\n\nREAL PAGESPEED DATA (mobile): performance={psi.get('performance_score')}/100, "
                f"LCP={psi.get('lcp')}, CLS={psi.get('cls')}, TBT={psi.get('tbt')}, "
                f"FCP={psi.get('fcp')}, TTFB={psi.get('ttfb')}."
            )
            if desk:
                psi_evidence += (
                    f" DESKTOP: LCP={desk.get('lcp')}, CLS={desk.get('cls')}, "
                    f"TTFB={desk.get('ttfb')}, INP={desk.get('inp')}."
                )
            el = psi.get("lcp_element") or {}
            if el:
                psi_evidence += (
                    f"\nMEASURED LCP ELEMENT: {el.get('snippet') or el.get('selector')}"
                    f" ({'an image' if el.get('is_image') else 'NOT an image'})."
                    + ("" if el.get("is_image") else
                       " Preloading or re-compressing any image therefore cannot improve "
                       "this page's LCP - the work is the font and CSS that block this "
                       "element from painting. Do not recommend image preloading here.")
                )
            psi_evidence += (
                " Top opportunities: "
                + "; ".join(f"{o['issue']} (~{o['savings_ms']}ms)" for o in psi.get("top_opportunities", [])[:4])
                + "\nGround your audit in THESE measured numbers, don't guess speed. Where "
                  "a measurement above and a crawled signal disagree, the measurement is "
                  "what the site does - report that and drop the inference."
            )

        from app.services.seo.seo_audit_service import SeoAuditService
        import json as _json
        try:
            facts = SeoAuditService().gather(url)
            # The crawl guesses at things PageSpeed measures (which element is the LCP,
            # which images shift layout). Where they disagree the measurement wins, and it
            # has to win HERE - before the model reads the facts - or it faithfully reports
            # the overruled guess and the report contradicts itself.
            from app.services.seo.seo_report_builder import reconcile_with_measurement
            facts = reconcile_with_measurement(facts, psi if psi_ok else None)
        except Exception as e:
            log.warning(f"seo fact gather failed: {e}")
            facts = {"error": str(e)[:160]}

        # Not a single page came back, so there is nothing to grade. Publishing anyway gave
        # a typo'd domain a score of 27/100, an F, ticks beside "HTTPS Enabled" and
        # "Canonical Host Consistent", and three suggested fixes - a full assessment of a
        # site that does not exist.
        if facts.get("error") == "site_unreachable":
            hint = self._nearest_known_host(url)
            return self._err(
                "site_audit",
                f"{facts.get('detail') or 'The site could not be reached'}. Nothing was "
                f"crawled, so there is nothing to audit."
                + (f" Did you mean {hint}?" if hint else
                   " Check the spelling and that the site is live, then run it again."))
        # Signals the report builder turns into findings itself are withheld here, or the
        # same fault is reported twice in different words and different numbers.
        from app.services.seo.seo_report_builder import facts_for_model
        crawl_evidence = (
            "\n\nCRAWLED FACTS (fetched from the live site just now - this is what it "
            "really serves):\n" + _json.dumps(facts_for_model(facts), indent=1)[:6000] +
            "\n\nEvery issue you report must be visible IN THIS DATA. If a page has a "
            "meta description here, it has one; if the sitemap resolved, it exists; if "
            "robots.txt does not block assets, it does not. Do NOT report the faults "
            "sites commonly have - report the ones this site actually has, and say "
            "nothing about anything not covered above (backlinks, Search Console "
            "submission, or pages outside this crawl) because you did not look at it.\n"
            "Write for the founder: name what is wrong in plain words. Never quote the "
            "field names or raw values from this JSON - 'hero_preloaded = false' is a "
            "note to yourself, not a finding someone can act on."
        )

        web = self._search_web(f"site:{url} SEO issues")
        data = self._llm_json_ctx(
            f"SEO site audit for '{url}' (focus: {focus}).\n"
            "Return JSON: {\"issues\": [{\"category\": str, \"issue\": str, "
            "\"severity\": str (critical/warning/info), \"recommendation\": str, "
            "\"impact\": str}]}\n"
            "Principles:\n"
            "- Only report findings visible in the crawled facts / PageSpeed evidence below.\n"
            "- Do NOT restate PageSpeed opportunities already listed in REAL PAGESPEED DATA "
            "(those are attached programmatically).\n"
            "- Do NOT invent international markets, competitor DR/DA, backlink counts, "
            "search volumes, review scores, or 'typical' savings milliseconds.\n"
            "- Put each issue in ONE category: Technical, On-Page, Content, Schema, Social, "
            "Off-Page, Performance/UX, Local, Keyword, or Competitor.",
            evidence=web + psi_evidence + crawl_evidence,
            recall_query=f"site audit {url}",
        )
        issues = data.get("issues") or []
        if not issues and not psi_ok:
            return self._empty_llm("site_audit")

        # The styled HTML is the audit deliverable. Do not also publish a raw XLSX:
        # it creates a second file chip and makes the founder choose between two
        # representations of the same report.
        self._auto_save(f"Site audit for '{url}': {len(issues)} issues, "
                        f"perf={psi.get('performance_score') if psi_ok else 'n/a'}, "
                        f"critical={sum(1 for i in issues if i.get('severity')=='critical')}")

        # Two-level reporting: Executive first; Deep Dive saved for on-demand publish.
        from app.services.seo.seo_report_builder import build_seo_audit_bundle, diff_audits
        bundle = build_seo_audit_bundle(url, facts if not facts.get("error") else {},
                                        psi if psi_ok else None, issues)
        host = url.replace("https://", "").replace("http://", "").rstrip("/")
        exec_preview = bundle["executive_preview"]

        # Read BEFORE publishing - a moment later the latest audit of this site is this
        # one, and the report would diff against itself. Every run used to start from zero,
        # so a founder who had fixed twelve things got a report that looked exactly like
        # the one that told them to.
        try:
            from app.services.analytics.research_deliverable_service import ResearchDeliverableService
            prior = ResearchDeliverableService().find_latest_seo_sidecar(self.company_id, url)
            changes = diff_audits((prior or {}).get("executive_preview"), exec_preview)
            if changes:
                exec_preview["since_last_audit"] = changes
                bundle["deep_dive_preview"]["since_last_audit"] = changes
        except Exception as e:
            log.debug(f"audit diff skipped: {e}")
        manifest = self._publish_report(
            f"SEO Executive Report - {host}",
            bundle["executive_spec"],
            extra={
                "report_variant": "seo_executive",
                "seo_preview": exec_preview,
                "deep_dive_available": True,
            },
            sidecar={
                "kind": "seo_audit",
                "url": url,
                "deep_dive_spec": bundle["deep_dive_spec"],
                "deep_dive_preview": bundle["deep_dive_preview"],
                "executive_preview": exec_preview,
            },
        )
        report_id = (manifest or {}).get("report_id")

        result = {
            "success": True,
            "url": url,
            "report_level": "executive",
            "overall_score": bundle["overall"],
            "issues_count": len(bundle["issues"]),
            "critical_count": exec_preview["counts"]["critical"],
            "report_id": report_id,
            "issues": self._sample(issues),
            "instruction": (
                "An EXECUTIVE SEO report was published (scorecard + top issues + quick wins) - "
                "this is Report 1 for the founder. Summarise overall score and the top 2-3 "
                "findings in 3-5 short lines. Then ASK clearly: "
                "'Want the Deep Dive report? It has evidence, schema snippets, and step-by-step "
                "fixes for each issue.' "
                "Do NOT publish or narrate the full deep dive unless they say yes - then call "
                "seo_audit_deep_dive (pass report_id "
                f"'{report_id}' if available)."
            ),
        }
        # A report that fails its own consistency rules is not presented as finished.
        #
        # self_check runs on every audit and used to only write a log line, which nobody
        # reads - so a run that contradicted itself shipped looking exactly like one that
        # did not, and was found weeks later by a founder reading it. The founder is not
        # shown the internal rule text; they are told plainly that this run did not come out
        # consistent and offered a re-run, which is the honest thing to say and the thing
        # that gets it reported back to us.
        if bundle.get("self_check"):
            log.error("SEO self-check failed for %s: %s", url, "; ".join(bundle["self_check"]))
            result["self_check_failed"] = bundle["self_check"]
            result["instruction"] = (
                "BEFORE summarising anything: tell the founder plainly that this audit did "
                "not pass our own consistency checks, so some findings in it may be wrong - "
                "name the score and the top findings only as provisional, and offer to run "
                "it again. Do not describe the report as complete or ready to act on. "
                + result["instruction"]
            )
        if psi_ok:
            result["pagespeed"] = {"performance_score": psi.get("performance_score"),
                                   "lcp": psi.get("lcp"), "cls": psi.get("cls"), "tbt": psi.get("tbt"),
                                   "source": "Google PageSpeed Insights (real)"}
        if not facts.get("error"):
            sm = facts.get("sitemap") or {}
            result["crawled"] = {
                "pages_checked": facts.get("pages_checked"),
                "robots_txt": (facts.get("robots") or {}).get("exists"),
                "sitemap_reachable": sm.get("reachable"),
                "sitemap_urls": sm.get("url_count"),
                "source": "fetched live",
            }
        return (result, {
            "type": "site_audit",
            "url": url,
            "agent": self.ROLE,
            "report_variant": "seo_executive",
            "report_id": report_id,
            "seo_preview": exec_preview,
            "deep_dive_available": True,
        })

    def _seo_audit_deep_dive(self, args: dict):
        """Publish Report 2 (Deep Dive) from the sidecar saved by site_audit, with the
        content scorecard and E-E-A-T folded in as a section."""
        from app.services.analytics.research_deliverable_service import ResearchDeliverableService
        svc = getattr(self, "_files", None) or ResearchDeliverableService()
        report_id = (args.get("report_id") or "").strip() or None
        url_hint = (args.get("url") or "").strip() or None
        if not url_hint:
            try:
                url_hint, _ = self._resolve_url(args)
            except Exception:
                url_hint = None

        sidecar = None
        if report_id:
            sidecar = svc.read_sidecar(self.company_id, report_id)
            if sidecar:
                sidecar = {**sidecar, "report_id": report_id}
        if not sidecar:
            sidecar = svc.find_latest_seo_sidecar(self.company_id, url_hint)

        if not sidecar or not sidecar.get("deep_dive_spec"):
            return self._err(
                "seo_audit_deep_dive",
                "No executive SEO audit found to expand. Run site_audit first, then ask for the deep dive.",
            )

        url = sidecar.get("url") or url_hint or "site"
        host = url.replace("https://", "").replace("http://", "").rstrip("/")
        parent_id = sidecar.get("report_id")
        preview = sidecar.get("deep_dive_preview") or {}

        # Fold the content scorecard and E-E-A-T into THIS report rather than emitting a
        # second one. Now possible because analyze_content_quality returns data instead of
        # publishing (see its docstring). Copied, not mutated, so re-running the deep dive
        # from the same sidecar never stacks duplicate sections onto the stored spec.
        spec = dict(sidecar["deep_dive_spec"])
        added = [s for s in (self._content_quality_section(url), self._entity_section(url)) if s]
        added += self._content_opportunity_sections(url)
        if added:
            spec["extra_sections"] = list(spec.get("extra_sections") or []) + added

        manifest = self._publish_report(
            f"SEO Deep Dive - {host}",
            spec,
            report_id=parent_id,  # same folder as executive when possible
            extra={
                "report_variant": "seo_deep_dive",
                "seo_preview": preview,
                "deep_dive_available": False,
            },
        )
        return ({
            "success": True,
            "url": url,
            "report_level": "deep_dive",
            "report_id": (manifest or {}).get("report_id") or parent_id,
            "issues_count": len(preview.get("issues") or []),
            "instruction": (
                "Deep Dive SEO report published - expandable issue detail with evidence, "
                "recommended fixes, and schema snippets where relevant. Point the founder "
                "at the report; summarise 1-2 highest-impact fixes only."
            ),
        }, {
            "type": "seo_audit_deep_dive",
            "url": url,
            "agent": self.ROLE,
            "report_variant": "seo_deep_dive",
            "report_id": (manifest or {}).get("report_id") or parent_id,
            "seo_preview": preview,
        })

    def _seo_audit_spec(self, url: str, facts: dict, psi: dict | None, issues: list) -> dict:
        """Compat wrapper - full deep-dive HTML spec (used by older callers/tests)."""
        from app.services.seo.seo_report_builder import build_seo_audit_bundle
        return build_seo_audit_bundle(url, facts or {}, psi, issues or [])["deep_dive_spec"]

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
            from app.services.seo.seo_audit_service import SeoAuditService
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

        # A brief written from a keyword alone describes whatever the keyword sounds like.
        # Asked for one on "Nucleo Analytics" it produced "Empowering Data-Driven
        # Enterprises" with sections on dashboards and data visualisation - a data-analytics
        # firm invented out of the word "Analytics". The real business is a digital
        # marketing agency, and its own site says so on the homepage. Where there is a site
        # to read, the brief is written against what the business actually does.
        site = args.get("url") or self._site_for(args, "url", "domain")
        business = ""
        if site:
            body = self._fetch_page_text(site, cap=4000)
            if body:
                business = (
                    f"\n\nWHAT THIS BUSINESS ACTUALLY DOES (fetched from {site} just now):\n"
                    f"{body}\n\nThe brief is for THIS business. Its services, market and "
                    "vocabulary come from the copy above - never from what the brand name "
                    "sounds like. If the page contradicts your assumption about the "
                    "industry, the page is right."
                    + self._keyword_reality_check(kw, body, None)
                )

        web = self._search_web(f"{kw} best content 2026")
        data = self._llm_json_ctx(
            f"Create an SEO content brief for a {content_type} targeting '{kw}'"
            f"{self._opt('audience', audience)}.\n"
            "Return JSON: {\"brief\": {\"target_keyword\": str, \"secondary_keywords\": [str], "
            "\"word_count_target\": int, \"content_type\": str, "
            "\"outline\": [{\"heading\": str, \"level\": str, \"notes\": str}], "
            "\"internal_link_targets\": [str], \"competitor_urls_to_beat\": [str], "
            "\"unique_angle\": str, \"cta\": str}}",
            evidence=web + business,
            recall_query=f"content brief {kw}",
            max_tokens=2800,
            # The site is known from the arguments even when the sentence names only a
            # brand, and our own positioning has no place in a brief for someone else's
            # page - it came back pitching "AI Workforce Platforms: The Agentra Advantage"
            # inside an outline for the client's homepage.
            include_company_context=not self._is_foreign_site(site),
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
        from app.services.seo.seo_audit_service import SeoAuditService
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
        # The findings the crawl facts produce on their own, which this tool was throwing
        # away. Asked for a technical audit, it returned four green ticks - robots.txt
        # reachable, sitemap reachable, HTTPS, viewport - while the same facts, read by the
        # audit builder, showed that all 222 sitemap URLs carried the same build timestamp
        # and mobile LCP was 4.4s. Whichever tool the founder happens to name, the same
        # facts have to yield the same findings, or the two reports disagree about one site.
        try:
            from app.services.seo.seo_report_builder import build_seo_audit_bundle

            measured = [
                i for i in build_seo_audit_bundle(url, facts, None, [])["issues"]
                if i.get("measured") and i.get("category_id") in ("technical", "performance")
            ]
        except Exception as e:                       # a checklist is still worth returning
            log.warning(f"technical audit could not read measured findings: {e}")
            measured = []
        seen = {re.sub(r"\W+", "", str(c.get("check") or "").lower()) for c in checks}
        for m in measured:
            if re.sub(r"\W+", "", m["title"].lower()) in seen:
                continue
            checks.append({
                "area": "Performance" if m.get("category_id") == "performance" else "Technical",
                "check": m["title"],
                "status": "fail" if m.get("severity") == "critical" else (
                    "warning" if m.get("severity") == "warning" else "observation"),
                "detail": m.get("evidence") or "",
                "fix": " → ".join(m.get("fix_steps") or []) or m.get("recommendation") or "",
            })
        if not checks:
            return self._empty_llm("technical_seo_audit")
        # Problems first: a checklist that opens with four passes reads as a clean bill of
        # health, and the summary quoted from the top of it said exactly that.
        _order = {"fail": 0, "warning": 1, "observation": 2, "not checked": 3, "pass": 4}
        checks.sort(key=lambda c: _order.get(str(c.get("status") or "").lower(), 3))
        rows = [[c.get("area"), c.get("check"), c.get("status"),
                 c.get("detail"), c.get("fix")] for c in checks]
        if rows:
            self._publish_table(f"Technical SEO - {url}", ["area", "check", "status", "detail", "fix"], rows)
        self._auto_save(f"Technical SEO for '{url}': {len(checks)} checks, "
                        f"fails={sum(1 for c in checks if c.get('status')=='fail')}")
        return (
            {"success": True, "url": url, "checks_count": len(checks),
             # Counted, so the reply leads with what is wrong rather than with whatever
             # happened to be sampled first. Four passes at the top read as "all clear".
             "failed": sum(1 for c in checks if str(c.get("status")).lower() == "fail"),
             "warnings": sum(1 for c in checks if str(c.get("status")).lower() == "warning"),
             "passed": sum(1 for c in checks if str(c.get("status")).lower() == "pass"),
             "checks": self._sample(checks)},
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
        so the fetch behaves the same everywhere.

        Includes the copy a streaming framework ships as hydration data. On markup alone a
        4,000-word homepage read as 279 words, so every tool downstream judged a page it
        had barely seen: E-E-A-T called it short of depth, the entity pass missed most of
        its subjects, and the refresh scan called it thin. Googlebot renders JavaScript and
        reads all of it, so this has to as well."""
        from app.services.seo.seo_audit_service import _text, _NONTEXT, _hydration_text
        from app.core.http_client import get_client
        try:
            target = url if url.lower().startswith("http") else "https://" + url
            r = get_client().get(target, timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; Agentra-SEO/1.0)"},
                                 follow_redirects=True)
            if r.status_code != 200:
                return ""
            visible = _text(_NONTEXT.sub(" ", r.text))
            hydrated = _hydration_text(r.text, visible)
            body = (f"{visible}\n{hydrated}".strip() if hydrated else visible)
            if len(body) <= cap:
                return body
            # Cut at a word boundary. Slicing mid-word left "rac" and "icks" in the text,
            # and whatever reads it next - a grammar checker, an entity pass, an LLM -
            # takes them for something the page says.
            cut = body[:cap]
            return cut[:cut.rfind(" ")] if " " in cut else cut
        except Exception as e:
            log.debug(f"page text fetch failed [{url}]: {e}")
            return ""

    def _own_pages(self, url: str, max_pages: int) -> tuple[str, list[str]]:
        """(base_url, list of our own page URLs) - sitemap first, homepage links as
        fallback when the sitemap points at another domain. The one page-discovery path
        every site-wide tool shares, so 'what pages do we have' means the same thing to
        all of them."""
        from urllib.parse import urlparse
        from app.services.seo.seo_audit_service import SeoAuditService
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
        """Full live Google Search Console organic report - delegates to the shared builder
        so the SEO specialist and the marketing analyst produce the identical rich report.
        Real data, or an honest not-connected / brand-new-domain path. Nothing fabricated."""
        from app.services.analytics_report_builder import build_gsc_report
        return build_gsc_report(self, int(args.get("days") or 28))

    def _track_rankings(self, args: dict):
        domain = (args.get("domain") or "").strip() or self._known_domain()
        keywords = [k for k in (args.get("keywords") or []) if str(k).strip()][:25]
        if not domain or not keywords:
            return self._err("track_rankings",
                             "Need the keywords to track (the domain defaults to our own site).")
        location = args.get("location") or ""

        from app.services.seo.serp_rank_service import SerpRankService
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
            from app.services.analytics.analytics_reports_service import AnalyticsReportsService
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
            from app.services.seo.seo_audit_service import SeoAuditService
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
            from app.services.seo.seo_audit_service import SeoAuditService
            from app.services.seo.pagespeed_service import PageSpeedService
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

        from app.services.seo.seo_audit_service import SeoAuditService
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

        from app.services.seo.seo_audit_service import SeoAuditService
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
                from app.services.seo.seo_audit_service import SeoAuditService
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
        # No URL passed to THIS tool. Before defaulting to our own site, honour the site
        # this task was actually scoped to: a founder who said "audit example.com" did not
        # ask us to audit our own site, and the model sometimes forgets to pass the URL to
        # each audit tool. The task's own target wins over the company default here.
        task_url = self._url_in_task()
        if task_url and not (own and self._looks_like_name_guess(task_url, own)):
            return task_url, None
        if own:
            return own, None
        return "", self._err(
            "seo",
            "No URL given and no website is set for this company. Ask the founder for their "
            "site URL, or set the company website - do NOT guess a domain from the company name.")

    def _site_for(self, args: dict, *keys: str) -> str:
        """The site a tool should work on: an explicit arg, else the site THIS TASK named,
        else our own.

        Several tools read `args.get("domain") or self._known_domain()` directly, skipping
        _resolve_url's middle step. When the model forgot to pass the domain, those fell
        straight through to our own website - so "content optimization for
        nucleoanalytics.com" came back containing a content-refresh scan of agentra.live's
        pages. Mixing another site's data into a report about someone else's site is the
        same failure that put an unrelated competitor's numbers in an audit before.
        """
        self._site_was_assumed = ""
        for k in (keys or ("domain", "url")):
            v = (args.get(k) or "").strip()
            if v:
                return v
        own = self._known_domain()
        task_url = self._url_in_task()
        if task_url and not (own and self._looks_like_name_guess(task_url, own)):
            return task_url
        # Falling through to our own site is a guess, and a silent one produced a report
        # titled with our domain, about our pages, in answer to "optimize content for
        # nucleoanalytics". Guessing a domain from a bare brand name would be worse, so the
        # fallback stands - but it is recorded, and the tools say which site they used.
        if own:
            self._site_was_assumed = own
        return own or ""

    def _nearest_known_host(self, url: str) -> str:
        """A host we have audited before that is one or two typos away from this one.

        "nucloeanalytics.com" is a transposition of a site audited an hour ago. Telling
        someone their domain does not resolve is correct but unhelpful when we can see what
        they meant; guessing from nothing would not be, so only hosts already on file count.
        """
        import difflib
        from urllib.parse import urlparse
        target = (urlparse(url if "//" in url else f"//{url}").hostname or "").lower()
        target = target.removeprefix("www.")
        if not target:
            return ""
        known: set[str] = set()
        try:
            from app.services.analytics.research_deliverable_service import _STORAGE_ROOT
            import json as _json
            root = _STORAGE_ROOT / self.company_id
            for d in (root.iterdir() if root.is_dir() else []):
                side = d / "sidecar.json"
                if not side.is_file():
                    continue
                blob = _json.loads(side.read_text(encoding="utf-8"))
                if blob.get("kind") != "seo_audit":
                    continue
                h = (urlparse(blob.get("url") or "").hostname or "").lower().removeprefix("www.")
                if h and h != target:
                    known.add(h)
        except Exception as e:
            log.debug(f"known-host lookup failed: {e}")
            return ""
        # Tight cutoff: a near-miss is worth offering, a different site is not.
        match = difflib.get_close_matches(target, sorted(known), n=1, cutoff=0.9)
        return match[0] if match else ""

    def _url_in_task(self) -> str:
        """The site this task is actually about, read from the task text - so an audit the
        founder scoped to a specific URL defaults to THAT site, not our own, even when the
        model forgets to pass it to a particular audit tool.

        A bare host counts. People write "audit nucleoanalytics.com", not
        "https://nucleoanalytics.com/", and requiring the scheme sent that request to our
        own site instead - the report then came back titled with our domain, about our
        pages, in answer to a question about someone else's.
        """
        import re
        task = getattr(self, "_task", "") or ""
        m = re.search(r"https?://[^\s)\]]+", task)
        if m:
            return m.group(0).rstrip(".,);]")
        # A hostname with a real TLD, not a sentence's full stop: "nucleoanalytics.com"
        # matches, "optimize content. now" does not.
        m = re.search(r"\b((?:[a-z0-9-]+\.)+[a-z]{2,})(/[^\s)\]]*)?", task, re.I)
        if m and not m.group(1).lower().endswith((".jpg", ".png", ".pdf", ".md")):
            return "https://" + m.group(0).rstrip(".,);]")
        return ""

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
            from app.services.analytics.research_deliverable_service import ResearchDeliverableService
            for d in ResearchDeliverableService().list_recent(self.company_id, limit=40):
                if (d.get("created") or "") >= week_ago.date().isoformat():
                    produced.append({"title": d.get("title"), "date": d.get("created")})
        except Exception as e:
            log.debug(f"weekly report shelf read failed: {e}")

        # 3. Current site health from a fresh crawl (free, always available).
        health = {}
        if domain:
            try:
                from app.services.seo.seo_audit_service import SeoAuditService
                from app.services.seo.pagespeed_service import PageSpeedService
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
            from app.services.analytics.analytics_reports_service import AnalyticsReportsService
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
        # Measured: planner filled keyword="your primary keyword" when the founder asked
        # for a generic SEO report - that is a site_audit, not this snapshot.
        if not kw or re.search(
            r"^(your\s+)?(primary\s+)?keyword$|placeholder|example|todo|tbd|\.\.\.",
            kw, re.I,
        ):
            return (
                {"error": "seo_report needs a real primary keyword the page targets. "
                          "For 'SEO report for my website', call site_audit instead."},
                {"type": "error", "tool": "seo_report", "hint": "site_audit"},
            )
        competitors = [c for c in (args.get("competitors") or []) if str(c).strip()][:3]

        from app.services.seo.seo_audit_service import SeoAuditService, _text, _NONTEXT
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
            r = get_client().get(target, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; Agentra-SEO/1.0)"},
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
            from app.services.analytics.analytics_reports_service import AnalyticsReportsService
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
        from app.services.seo.seo_audit_service import _line as _hline
        schema = page.get("jsonld_types") or []
        # Every heading on the page, not the crawler's eight-item sample.
        #
        # h2_sample is capped at 8 and a site's footer usually gets there first: on a
        # 3,564-word article with 18 H2s, the sample was "Quick Links / Services / Policy /
        # Contact Info / Frequently Asked Questions / ..." - so the FAQ's question headings,
        # the whole reason the section exists, sat below the cut and the diagnosis reported
        # "only 1 question heading, fewer than most competitors". The full HTML is already
        # in hand here; counting from it costs nothing and cannot be truncated. H3s count
        # too, because FAQ entries are as often H3 as H2.
        _headings = [_hline(h) for h in
                     _re.findall(r"<h[23][^>]*>(.*?)</h[23]>", html or "", _re.I | _re.S)]
        return {
            "word_count": page.get("word_count"),
            "h2_count": page.get("h2_count"),
            "has_comparison_table": bool(_re.search(r"<table", html, _re.I)),
            "has_faq_schema": "FAQPage" in schema or "QAPage" in schema,
            "question_headings": sum(1 for h in _headings if h.strip().endswith("?")),
            "recent_year_mentioned": bool(_re.search(rf"\b{__import__('datetime').datetime.now().year}\b", html)),
            "schema_types": schema,
        }

    @staticmethod
    def _length_verdict(our_words: int, ranking_words: list[int]) -> dict:
        """Whether this page is actually short, judged against the pages it competes with.

        A 3,564-word article came back "128 words below the median of top-ranking pages"
        with a HIGH-priority action to add 150-200 words - a 3.5% gap, well inside the
        spread of four samples, turned into padding work on an already long piece.

        A median over a handful of pages is a weak estimate, and the model cannot see how
        weak; handed a bare deficit it will always find something to say about it. The
        comparison set carries its own answer: below every page ranking above us is a claim
        worth acting on, and landing inside their range is not a finding at all. No fixed
        word count appears here, so it reads the same way for a 400-word product page as for
        a 4,000-word guide, on any site.
        """
        if not ranking_words:
            return {"shorter_than_every_ranking_page": False, "length_deficit": None,
                    "length_verdict": "no ranking pages could be measured for comparison"}
        lo, hi = min(ranking_words), max(ranking_words)
        if our_words >= lo:
            return {
                "shorter_than_every_ranking_page": False,
                "length_deficit": None,
                "length_verdict": (f"within the range of the {len(ranking_words)} ranking "
                                   f"pages measured ({lo}-{hi} words) - length is not what "
                                   f"separates this page from them"),
            }
        return {
            "shorter_than_every_ranking_page": True,
            "length_deficit": lo - our_words,
            "length_verdict": (
                f"shorter than {'the one ranking page' if len(ranking_words) == 1 else f'all {len(ranking_words)} ranking pages'} "
                f"measured ({lo}-{hi} words)"),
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

        from app.services.seo.seo_audit_service import SeoAuditService, _text, _NONTEXT, _H2
        from app.core.http_client import get_client
        import re as _re, json as _json
        svc = SeoAuditService()
        target = url if url.lower().startswith("http") else "https://" + url

        try:
            r = get_client().get(target, timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; Agentra-SEO/1.0)"},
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
                cr = get_client().get(u, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; Agentra-SEO/1.0)"},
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
            from app.services.analytics.analytics_reports_service import AnalyticsReportsService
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
        wcs = sorted(c["word_count"] or 0 for c in comps) if comps else []
        _our_wc = our_sig["word_count"] or 0
        _len = self._length_verdict(_our_wc, wcs)
        facts = {
            "our_word_count": _our_wc,
            # The set itself, and the verdict over it. The median used to be handed over as
            # its own named number, which reads as a target to hit - and a model given
            # "median 3,692" beside "ours 3,564" will always propose closing the gap, however
            # meaningless the gap is. The range says the same thing without implying a goal.
            "ranking_word_counts": wcs,
            **_len,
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

    @staticmethod
    def _keyword_support(keyword: str, page_text: str) -> dict:
        """How much a target keyword is actually supported by the page it will optimise.

        A keyword nobody supplied gets invented, and it gets invented from the brand name:
        "Nucleo Analytics" became "data analytics platform", and the page was then told to
        rewrite its title, H1, meta and opening paragraph around a business it is not in.
        Every recommendation downstream inherits that premise, so the deliverable is
        confidently, uniformly wrong.

        Support is counted, not matched against a vocabulary: the phrase itself, then its
        content words. A page that never once says the thing it is supposedly optimising
        for is the signal, and it needs no notion of which industries exist.
        """
        import re as _re
        text = (page_text or "").lower()
        kw = " ".join((keyword or "").lower().split())
        if not kw or len(text.split()) < 100:
            return {"checked": False}
        phrase = text.count(kw)
        # Words carrying the meaning - short glue words match everywhere and prove nothing.
        words = [w for w in kw.split() if len(w) > 3]
        hits = {w: text.count(w) for w in words}

        # Presence of the separate words is not support. Every word of "data analytics
        # platform" occurs on a digital-marketing homepage - "data" inside "data-driven",
        # "analytics" inside the brand name - so counting them individually passed a
        # keyword the page never once uses. What shows a page is ABOUT something is the
        # words appearing together; near_windows counts how often they actually do.
        near = 0
        if len(words) > 1 and all(hits.get(w) for w in words):
            spans = [[m.start() for m in _re.finditer(_re.escape(w), text)] for w in words]
            anchor, rest = spans[0], spans[1:]
            for pos in anchor:
                if all(any(abs(p - pos) <= 80 for p in other) for other in rest):
                    near += 1
        supported = phrase > 0 or near > 0 or (len(words) == 1 and bool(hits.get(words[0])))
        return {
            "checked": True, "supported": supported,
            "phrase_count": phrase, "near_count": near, "word_counts": hits,
            "evidence": (f'"{keyword}" appears {phrase} time(s) on the page, and its terms '
                         f'never appear together' if not supported else
                         f'"{keyword}" is supported on the page'),
        }

    def _keyword_from_page(self, page_text: str, page: dict | None) -> str:
        """The search phrase this page already presents itself as being about.

        Used to replace a keyword nobody asked for. Putting the correction in the evidence
        was not enough: the instruction at the top of the prompt still said "targeting
        'data analytics platform'", and a direct order outranks a note further down every
        time. The only way the guess stops framing the work is for it not to be the target.
        """
        body = (page_text or "")[:3000]
        if not body:
            return ""
        try:
            data = self._llm_json_ctx(
                "Read the page below and name the ONE search phrase it should rank for.\n"
                "- Take it from what the page sells or explains, in its own vocabulary.\n"
                "- 2-4 words, how a buyer would search, not a slogan and not the brand name.\n"
                'Return JSON: {"keyword": str}',
                evidence=(f"TITLE: {(page or {}).get('title', '')}\n"
                          f"H1: {(page or {}).get('h1_text', '')}\n\nCOPY:\n{body}"),
                recall_query="page target keyword",
                max_tokens=200,
            )
            return " ".join(str(data.get("keyword") or "").split())[:60]
        except Exception as e:
            log.debug(f"page keyword derivation failed: {e}")
            return ""

    def _resolve_target_keyword(self, keyword: str, page_text: str,
                                page: dict | None) -> tuple[str, str]:
        """(keyword to use, note for the reader). Replaces a guess with the page's subject.

        A keyword the founder typed is a decision and stands, however odd it looks - that
        is what optimisation is for. One chosen here, because the request named none, is an
        assumption, and it was being drawn from the brand name: "Nucleo Analytics" became
        "data analytics platform", and a digital marketing agency was told its title, H1,
        meta and opening paragraph all failed to mention a business it is not in.
        """
        kw = " ".join((keyword or "").lower().split())
        task = " ".join(str(getattr(self, "_task", "") or "").lower().split())
        if not kw or kw in task or not page_text:
            return keyword, ""
        derived = self._keyword_from_page(page_text, page)
        if not derived or derived.lower() == kw:
            return keyword, ""
        return derived, (
            f'No keyword was given, so "{keyword}" was assumed. The page does not present '
            f'itself that way, so it was optimised for "{derived}", taken from its own copy. '
            f'Say the word if you want "{keyword}" targeted instead - that is a repositioning, '
            f"not an optimisation, and it changes what this page is."
        )

    def _keyword_reality_check(self, keyword: str, page_text: str, page: dict | None) -> str:
        """Tell the model when the target keyword is its own guess, not the founder's ask.

        Asked only to "optimize the homepage content", nobody named a keyword, so one was
        invented - and it was invented from the brand name: "Nucleo Analytics" became "data
        analytics platform". The page, a digital marketing agency, was then told its title,
        H1, meta and opening paragraph all failed to mention a business it is not in. Every
        row inherited the premise, so the whole deliverable was confidently wrong.

        The test is not whether the keyword scores well on the page - a good keyword the
        page has not yet targeted is exactly what optimisation is for, and thresholds over
        word counts flagged "digital marketing agency" on a digital marketing agency. What
        distinguishes the two cases is where the keyword came from: one the founder typed
        is a decision to respect, one chosen here is an assumption to check against the
        page before building a report on it.
        """
        kw = " ".join((keyword or "").lower().split())
        task = " ".join(str(getattr(self, "_task", "") or "").lower().split())
        if not kw or kw in task:            # the founder named it - it stands
            return ""
        support = self._keyword_support(keyword, page_text)
        subject = " / ".join(x for x in [(page or {}).get("title"), (page or {}).get("h1_text")] if x)
        return (
            f'\n\nNOTE ON THE TARGET KEYWORD: "{keyword}" was NOT given by the founder - it '
            f"was chosen for this run. Before optimising for it, check it against the page "
            f"above. "
            + (f"The page presents itself as: {subject}. " if subject else "")
            + (f"({support.get('evidence')}.) " if support.get("checked") else "")
            + "If the page is not about that keyword, do NOT rewrite its title, H1 and "
              "opening paragraph around it - that is how a business gets told to become a "
              "different business. Optimise for what the page IS about, taken from its own "
              "copy, and make your FIRST item the correction: name the keyword that was "
              "assumed, say the page is not about it, and give the subject you used instead. "
              "If the keyword does fit, carry on and say nothing about this."
        )

    def _eeat_remediation(self, missing: list[str], text: str, page: dict | None) -> list[str]:
        """Turn each missing E-E-A-T signal into the change to make on THIS page.

        The score used to arrive with "E-E-A-T gap: add specific figures cited" beside it,
        which is the name of the check restated as an instruction. It tells a founder
        nothing they did not already read one line above, and every site gets the identical
        sentence. What makes the score useful is knowing where on their own page the gap
        is, and often the material already exists somewhere on the site and simply is not
        on this page - a case study carrying real numbers, a team page with credentials.
        That can only be written against the actual copy, so it is.
        """
        if not missing:
            return []
        body = (text or "")[:5000]
        if not body:
            return [f"E-E-A-T gap: add {m}." for m in missing]
        try:
            # Three fields, not one. Asked for a single "fix" string the model filled it
            # with a paste-ready example and invented the facts to do so - a named author
            # with a Fortune 500 history, "grew traffic 42%", "Featured in TechCrunch" -
            # because a helpful-sounding answer needs specifics and it had none. Splitting
            # out `you_must_supply` gives the unknowns somewhere honest to go, so the
            # instruction can stay concrete without the report writing the founder's claims
            # for them.
            data = self._llm_json_ctx(
                "A page was scored for E-E-A-T and these signals were NOT found:\n"
                + "\n".join(f"- {m}" for m in missing)
                + "\n\nFor each one, describe the change to make on THIS page.\n"
                "Fields:\n"
                "- `where`: the place on the page it goes, named in the page's own wording.\n"
                "- `change`: what to add, structurally - the shape of it, not a filled-in "
                "version. Never restate the signal's name as the instruction.\n"
                "- `you_must_supply`: the real facts the business has to provide before "
                "this can ship (a person's actual credentials, a client's actual numbers, "
                "publications that genuinely covered them). Empty string if none.\n"
                "Principles:\n"
                "- Where the copy already contains material that satisfies the signal but "
                "is not presented as such, point at it - surfacing what is there beats "
                "writing something new, and needs nothing supplied.\n"
                "- Invent nothing the founder would then have to make true. No example "
                "names a real company or publication, and no example contains a metric you "
                "made up: a founder who pastes 'Featured in Forbes' or 'grew traffic 45%' "
                "has published a lie on their own site. If it is not on the page, it "
                "belongs in `you_must_supply`.\n"
                'Return JSON: {"fixes": [{"signal": str, "where": str, "change": str, '
                '"you_must_supply": str}]}',
                evidence=f"THE PAGE'S OWN COPY:\n{body}",
                recall_query="E-E-A-T remediation",
            )
            out, seen = [], set()
            for f in (data.get("fixes") or []):
                sig = (f.get("signal") or "").strip()
                where = (f.get("where") or "").strip()
                change = (f.get("change") or "").strip()
                need = (f.get("you_must_supply") or "").strip()
                if not change or change.lower() in seen:
                    continue
                seen.add(change.lower())
                # `where` already carries its own preposition ("below the headline",
                # "within the Case Studies section"), so prefixing "In " reads as "In below".
                line = f"{sig}: " if sig else ""
                line += f"{where} - {change}" if where else change
                if need and need.lower() not in ("none", "n/a", "-"):
                    line += f" You need to supply: {need}"
                out.append(line)
            if out:
                return out[:len(missing)]
        except Exception as e:
            log.debug(f"eeat remediation failed: {e}")
        return [f"E-E-A-T gap: add {m}." for m in missing]

    @staticmethod
    def _score_eeat_pillars(page: dict, text: str) -> dict:
        """Score Experience, Expertise, Authoritativeness and Trust separately, 0-100.

        Google treats these as four different things, so collapsing them into one number
        ("4/4") hides the whole point: a site can be highly trustworthy and have no
        demonstrated experience, and those need opposite fixes. Each pillar is a weighted
        set of signals that were actually OBSERVED on the page, and every signal is
        reported alongside the score so a number can always be traced to what produced it.

        Replaces two checks that were quietly wrong: "outbound citations" was
        `html_bytes > 0`, which is true for any page that loads at all and so never
        failed, and "visible date" matched any 4-digit year in the text - a copyright
        footer was enough to pass it, while the crawler's real has_visible_date signal
        went unused.
        """
        import re as _re
        schema = [str(s).lower() for s in (page.get("jsonld_types") or [])]
        body = text or ""
        head = body[:4000]
        words = int(page.get("word_count") or 0)
        externals = int(page.get("external_links") or 0)

        def pct(signals: dict, weights: dict) -> int:
            got = sum(weights[k] for k, ok in signals.items() if ok)
            tot = sum(weights.values()) or 1
            return int(round(100 * got / tot))

        # Experience - evidence the author has actually DONE the thing.
        exp_sig = {
            "visible publish/update date": bool(page.get("has_visible_date")),
            "first-hand language (we tested / our team)": bool(
                _re.search(r"\b(we (tested|tried|built|used|ran|found)|our (team|clients?|experience))\b", body, _re.I)),
            "case studies or results shown": bool(
                _re.search(r"\b(case stud(y|ies)|before and after|results?:|testimonial)\b", body, _re.I)),
            "specific figures cited": bool(_re.search(r"\b\d+(\.\d+)?\s?(%|percent|x)\b", body)),
        }
        exp_w = {"visible publish/update date": 3, "first-hand language (we tested / our team)": 3,
                 "case studies or results shown": 2, "specific figures cited": 2}

        # Expertise - who wrote it and how deeply.
        expert_sig = {
            "named author or Person schema": ("person" in schema
                                              or bool(_re.search(r"\bby [A-Z][a-z]+", head))),
            "author credentials / bio": bool(
                _re.search(r"\b(founder|ceo|cto|director|phd|md|certified|years of experience|specialis)\b", body, _re.I)),
            "substantive depth (600+ words)": words >= 600,
            "structured headings": int(page.get("h2_count") or 0) >= 2,
        }
        expert_w = {"named author or Person schema": 3, "author credentials / bio": 3,
                    "substantive depth (600+ words)": 2, "structured headings": 2}

        # Authoritativeness - recognition beyond the page's own claims.
        auth_sig = {
            "cites external sources": externals >= 2,
            "Organization schema": "organization" in schema or "localbusiness" in schema,
            "breadcrumb / site hierarchy": bool(page.get("has_breadcrumb")),
            "references named brands or publications": bool(
                _re.search(r"\b(according to|source:|study by|report(ed)? by|featured in)\b", body, _re.I)),
        }
        auth_w = {"cites external sources": 3, "Organization schema": 2,
                  "breadcrumb / site hierarchy": 2, "references named brands or publications": 3}

        # Trust - can a stranger verify and contact this business. Read off the page's own
        # copy: has_email / has_phone / has_address_hint are site-level signals living under
        # facts["local_signals"], never on a page dict, so asking a page for them returned
        # False every time. The report then scored Trust 30/100 for "missing contact email,
        # phone number, physical address" while its own Local SEO section listed all three
        # as present, from the same crawl.
        has_email = bool(page.get("has_email")
                         or _re.search(r"[\w.+-]+@[\w-]+\.[\w.]{2,}", body))
        has_phone = bool(page.get("has_phone") or _re.search(
            r"(?:\+\d{1,3}[\s-]?)?(?:\(?\d{3,5}\)?[\s.-]?){2,3}\d{3,4}", body))
        has_address = bool(
            page.get("has_address_hint")
            or _re.search(r"\b\d{5,6}\b.{0,40}\b(india|usa|uk|canada|australia)\b", body, _re.I)
            or _re.search(r"\b(street|road|avenue|sector|suite|floor|industrial area)\b",
                          body, _re.I))
        # Some route to a human, of any kind. A phone number and a street address are the
        # right bar for a business people visit; asked of a self-serve product they are the
        # wrong one, and the audit scored a global SaaS 30/100 on Trust for not printing a
        # postal address. What E-E-A-T is actually asking is whether a stranger can reach
        # whoever is behind the site, and a contact or demo page answers that.
        reachable = has_email or has_phone or bool(
            _re.search(r"\b(contact us|book a demo|request a demo|talk to (us|sales)|"
                       r"get in touch|support)\b", body, _re.I))
        local_business = has_phone or has_address

        trust_sig = {
            "secure (HTTPS)": str(page.get("url") or "").startswith("https://"),
            "a way to reach a human": reachable,
            "contact email published": has_email,
        }
        trust_w = {"secure (HTTPS)": 3, "a way to reach a human": 3,
                   "contact email published": 2}
        # Only judged where they are the point. A business with a phone or an address is
        # telling us it serves people somewhere, and then a complete NAP is a real signal.
        if local_business:
            trust_sig["phone number published"] = has_phone
            trust_sig["physical address"] = has_address
            trust_w["phone number published"] = 2
            trust_w["physical address"] = 2

        return {
            "Experience": {"score": pct(exp_sig, exp_w), "signals": exp_sig},
            "Expertise": {"score": pct(expert_sig, expert_w), "signals": expert_sig},
            "Authoritativeness": {"score": pct(auth_sig, auth_w), "signals": auth_sig},
            "Trust": {"score": pct(trust_sig, trust_w), "signals": trust_sig},
        }

    def _content_quality_section(self, url: str) -> dict | None:
        """The content scorecard and E-E-A-T shaped as a deep-dive section.

        Returns None rather than an error row when the page can't be read: the audit is
        still valid without this, and a section that only says "couldn't fetch" is noise
        in a report the founder is reading for fixes.
        """
        try:
            data = self.analyze_content_quality(url=url)
        except Exception as e:
            log.warning(f"content quality section skipped for {url}: {e}")
            return None
        if not data or data.get("error"):
            return None

        scores = data.get("scores") or {}
        rows = []
        # Pillars first and scored out of 100 - Google treats these as four separate
        # things, and a single combined number hides which one is actually weak.
        pillars = (data.get("eeat") or {}).get("pillars") or {}
        for name, p in pillars.items():
            weak = [s for s, ok in (p.get("signals") or {}).items() if not ok]
            rows.append([f"E-E-A-T · {name}",
                         f"{p.get('score')}/100" + (f" — missing: {', '.join(weak)}" if weak else "")])
        rows += [[k.replace("_", " ").title(), str(v)] for k, v in scores.items()]
        # Show the grammar issues, not just how many. A count the reader cannot inspect is
        # a number they have to take on trust, and "89 issues" with nothing behind it reads
        # as either alarming or made up depending on the reader.
        for i, s in enumerate((data.get("grammar_samples") or [])[:10], 1):
            detail = f'"{s.get("found")}" — {s.get("message")}' if s.get("found") else s.get("message", "")
            if s.get("suggestion"):
                detail += f' → suggested: {s["suggestion"]}'
            rows.append([f"Grammar example {i}", detail])
        # Fixes carry the priority the analyser already assigned - the founder reads this
        # section for what to DO, so they belong in the same table, flagged.
        for r in (data.get("recommendations") or [])[:8]:
            rows.append([f"Fix ({r.get('priority')})", r.get("fix") or ""])

        eeat = data.get("eeat") or {}
        total = eeat.get("total") or 0
        # Say which page this is about. E-E-A-T is scored from ONE page's own copy, while
        # the Local SEO section reports site-level signals from the whole crawl, so the two
        # can legitimately differ - a contact detail in the footer of a page this scan did
        # not read is present for Local SEO and absent here. Unlabelled, the reader sees
        # only a report contradicting itself.
        scope = (f"Scored from the copy of {url} alone" if url else
                 "Scored from the supplied copy alone")
        note = (
            f"{scope} - the Local SEO section covers site-wide signals, so the two can "
            f"differ. E-E-A-T {eeat.get('present', 0)}/{total} signals present" + (
                f" - missing: {', '.join(eeat.get('missing') or [])}."
                if eeat.get("missing") else "."
            )
            if total else
            f"{scope}. Grammar, readability and originality are computed, not estimated."
        )
        return {
            "heading": "Content quality & E-E-A-T",
            "icon": "✍️",
            "accent": "violet",
            "note": note,
            "table": {"headers": ["Signal", "Value"], "rows": rows},
        }

    def analyze_content_quality(self, url: str = "", text: str = "") -> dict:
        """PURE content analysis - computes and returns, publishes nothing.

        Split out of _content_quality_report so the same measurements can be delivered two
        ways: as its own report when the founder asks for content specifically, and folded
        into the SEO deep dive as a section. Every analyser in this file previously
        computed AND published in one call, which is why a single request could come back
        as four separate reports and why these scores could never appear inside the audit.

        Returns {"error": str} or {"scores", "recommendations", "eeat", "url"}.
        """
        url = (url or "").strip()
        text = (text or "").strip()
        page_signals = {}
        if url and not text:
            text = self._fetch_page_text(url, cap=12000)
            if not text:
                return {"error": f"Could not read {url} to score it."}
            from app.services.seo.seo_audit_service import SeoAuditService
            page_signals = SeoAuditService()._page(url if url.startswith("http") else "https://" + url)
        if not text or len(text) < 120:
            return {"error": "Need a URL or a body of text (120+ chars) to score."}

        from app.services.content.content_quality import craft_signals
        q = self._quality
        grammar = q.grammar_check(text)
        # A check that did not run (or ran on part of the page) is "not checked", not 0.
        gram_issues = grammar.get("issues") if grammar.get("status") == "verified" else None
        craft = craft_signals(text)
        scored = q.score(text)                    # higher = more AI-like
        ai_score, verified = scored.score, scored.verified
        flesch = self._flesch(text)

        # E-E-A-T from real page signals when we fetched a URL.
        import re as _re
        eeat_present = eeat_total = 0
        eeat_missing = []
        eeat_pillars: dict = {}
        if page_signals:
            eeat_pillars = self._score_eeat_pillars(page_signals, text)
            eeat_total = sum(len(p["signals"]) for p in eeat_pillars.values())
            eeat_present = sum(1 for p in eeat_pillars.values()
                               for ok in p["signals"].values() if ok)
            eeat_missing = [f"{name} ({pillar})"
                            for pillar, p in eeat_pillars.items()
                            for name, ok in p["signals"].items() if not ok]

        # Turn the measurements into prioritised fixes - the report's whole point.
        recs = []
        if gram_issues:
            recs.append({"priority": "high" if gram_issues > 8 else "medium",
                         "fix": f"Correct {gram_issues} grammar/style issue(s) flagged by the checker."})
        if flesch is not None and flesch < 50:
            recs.append({"priority": "high", "fix": f"Readability is hard (Flesch {flesch}). Shorten "
                         "sentences and prefer plain words; aim for 60+."})
        # No contraction, rhythm or stock-phrase fixes: measured against ZeroGPT, none of
        # them tracked the score (docs/content-quality-gate.md).
        if verified and ai_score > 60:
            recs.append({"priority": "high", "fix": f"A detector reads this as {ai_score}% AI - "
                         "rewrite the flattest sections in a real voice before publishing."})
        for fix in self._eeat_remediation(eeat_missing, text, page_signals):
            recs.append({"priority": "medium", "fix": fix})
        recs.sort(key=lambda r: {"high": 0, "medium": 1, "low": 2}.get(r["priority"], 3))

        scores = {
            "grammar_issues": (gram_issues if gram_issues is not None
                               else f"not checked ({grammar.get('status') or 'failed'})"),
            "readability_flesch": flesch,
            "originality": (f"{100 - ai_score}/100 (detector)" if verified
                            else f"~{100 - ai_score}/100 (heuristic - unverified)"),
            "contractions": craft.get("contractions_reads"),
            "sentence_variety": craft.get("burstiness_reads"),
            "eeat": f"{eeat_present}/{eeat_total}" if eeat_total else "n/a (pass a URL to score E-E-A-T)",
            "brand_voice": "not scored here - consult brand_voice_specialist (Skylar)",
        }
        return {
            "url": url or None,
            "scores": scores,
            "recommendations": recs,
            # "89 grammar issues" invites "show me" and a bare count cannot answer it.
            "grammar_samples": grammar.get("samples") or [],
            "eeat": {"present": eeat_present, "total": eeat_total, "missing": eeat_missing,
                     "pillars": eeat_pillars},
        }

    def _content_quality_report(self, args: dict):
        """Score the actual text on grammar, readability, originality and E-E-A-T, then
        list the fixes worth making. Each number is computed, not felt: grammar from
        LanguageTool, readability from Flesch, originality from the AI-likeness pass,
        E-E-A-T from on-page signals. A report ends with what to DO, not just the scores.

        Thin wrapper over analyze_content_quality - this one publishes."""
        url = (args.get("url") or "").strip()
        data = self.analyze_content_quality(url, (args.get("text") or "").strip())
        if data.get("error"):
            return self._err("content_quality_report", data["error"])
        scores, recs = data["scores"], data["recommendations"]
        rows = [[k, str(v)] for k, v in scores.items()]
        rows += [["FIX (" + r["priority"] + ")", r["fix"]] for r in recs]
        self._publish_table(f"Content quality report{(' - ' + url) if url else ''}",
                            ["metric", "value"], rows)
        self._auto_save(f"Content quality report{(' for ' + url) if url else ''}: "
                        f"{scores['grammar_issues']} grammar, Flesch {scores['readability_flesch']}, "
                        f"{len(recs)} fixes")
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
        from app.services.analytics.analytics_reports_service import AnalyticsReportsService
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
        url = self._site_for(args, "domain", "url")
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

        from app.services.seo.seo_audit_service import SeoAuditService
        svc = SeoAuditService()
        assessed = []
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

            # On-page content faults worth fixing even when nothing is DECAYING. Scanning
            # 20 pages and reporting one - because only one crossed a decay threshold -
            # reads as "your content is fine" when several pages have a missing meta
            # description or no H1. Every page gets assessed; decay reasons stay separate
            # from these so the "why it's decaying" column keeps its meaning.
            opportunities = []
            tlen = len(p.get("title") or "")
            if tlen == 0:
                opportunities.append("no title tag")
            elif tlen > 60:
                opportunities.append(f"title {tlen} chars (over 60)")
            elif tlen < 30:
                opportunities.append(f"title only {tlen} chars")
            mdlen = p.get("meta_description_length") or len(p.get("meta_description") or "")
            if not (p.get("meta_description") or "").strip():
                opportunities.append("no meta description")
            elif mdlen < 70:
                opportunities.append(f"meta description only {mdlen} chars")
            h1n = p.get("h1_count") or 0
            if h1n == 0:
                opportunities.append("no H1")
            elif h1n > 1:
                opportunities.append(f"{h1n} H1s")
            if (p.get("h2_count") or 0) == 0:
                opportunities.append("no H2 structure")
            if p.get("duplicate_alt_values"):
                opportunities.append(f"duplicate image alt ({len(p['duplicate_alt_values'])})")
            if (p.get("img_count") or 0) > (p.get("img_with_alt") or 0):
                opportunities.append(
                    f"{(p.get('img_count') or 0) - (p.get('img_with_alt') or 0)} images without alt")
            if p.get("has_visible_date") is False:
                opportunities.append("no visible date")

            if reasons or opportunities:
                assessed.append({
                    "url": p["url"], "title": p.get("title"), "word_count": wc,
                    "reasons": reasons, "opportunities": opportunities,
                    "priority": ("high" if (len(reasons) >= 2 or (reasons and opportunities))
                                 else "medium" if reasons or len(opportunities) >= 2 else "low"),
                })

        rank = {"high": 0, "medium": 1, "low": 2}
        assessed.sort(key=lambda f: (rank.get(f["priority"], 3),
                                     -(len(f["reasons"]) + len(f["opportunities"]))))
        flagged = [f for f in assessed if f["reasons"]]
        rows = [[f["title"] or f["url"], f["word_count"],
                 "; ".join(f["reasons"]) or "not decaying",
                 "; ".join(f["opportunities"]) or "-",
                 f["priority"]]
                for f in assessed]
        if rows:
            self._publish_table(
                f"Content optimisation - {base}",
                ["page", "words", "decay signals", "on-page fixes", "priority"], rows)
        self._auto_save(f"Content scan of {base}: {len(flagged)} decaying, "
                        f"{len(assessed)}/{len(page_urls)} pages with work to do")
        return (
            {"success": True, "base_url": base, "pages_scanned": len(page_urls),
             "flagged": flagged[:15], "pages": assessed[:20],
             "declining_keywords": [{"keyword": k, **v} for k, v in declining.items()],
             "instruction": (
                 "Present the pages needing work, highest priority first. For each, name the "
                 "specific reason and what to change - decay signals (bump the year, expand the "
                 "thin page, re-optimise the slipping keyword) and on-page fixes (write the "
                 "missing meta description, add the H1, give images real alt text) are different "
                 "kinds of work, so keep them apart. Every item is read off the page or our own "
                 "rank history - do not add work that is not listed here."
                 if assessed else
                 "Every scanned page is clean: no decay signals and no on-page gaps. Say the "
                 "content is current rather than inventing work."),
             # No site was given and none could be read from the request, so our own was
             # used. Silently, that answered "optimize content for nucleoanalytics" with a
             # report titled with our domain, about our pages.
             **({"site_assumed": getattr(self, "_site_was_assumed", ""),
                 "instruction_prefix": (
                     f"OPEN BY SAYING THIS: no website was given, so this scanned "
                     f"{getattr(self, '_site_was_assumed', '')} - our own site. If they meant "
                     f"a different one, ask for the URL and offer to re-run.")}
                if getattr(self, "_site_was_assumed", "") else {})},
            {"type": "content_refresh_scan", "flagged": len(flagged),
             "pages_with_work": len(assessed), "agent": self.ROLE},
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

        from app.services.seo.seo_audit_service import SeoAuditService, _H2, _text, _NONTEXT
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
                r = get_client().get(u, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; Agentra-SEO/1.0)"},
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

        from app.services.seo.seo_audit_service import SeoAuditService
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
        url = self._site_for(args, "url", "domain")
        competitors = [c for c in (args.get("competitors") or []) if str(c).strip()][:3]

        ours = []
        base = url
        if url:
            base, page_urls = self._own_pages(url, 18)
            from app.services.seo.seo_audit_service import SeoAuditService
            svc = SeoAuditService()
            for u in page_urls:
                p = svc._page(u)
                if p.get("status") == 200 and p.get("title"):
                    ours.append({"title": p["title"], "url": p["url"]})

        comp_pages = []
        for c in competitors:
            _, cu = self._own_pages(c, 12)
            from app.services.seo.seo_audit_service import SeoAuditService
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
        company, not only this one: Agentra sells no products, but an e-commerce customer's
        Reese needs exactly this - and each check reads a real signal off the HTML rather
        than reciting what stores usually get wrong."""
        url = (args.get("url") or "").strip()
        if not url:
            return self._err("ecommerce_seo_audit", "url required (a product or category page)")
        page_type = (args.get("page_type") or "").strip().lower()
        from app.services.seo.seo_audit_service import SeoAuditService, _text, _NONTEXT
        from app.core.http_client import get_client
        import re as _re
        try:
            target = url if url.lower().startswith("http") else "https://" + url
            r = get_client().get(target, timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; Agentra-SEO/1.0)"},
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
        from app.services.seo.seo_audit_service import SeoAuditService, _text, _NONTEXT
        from app.core.http_client import get_client
        try:
            target = url if url.lower().startswith("http") else "https://" + url
            r = get_client().get(target, timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; Agentra-SEO/1.0)"},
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
        from app.services.seo.seo_audit_service import SeoAuditService, _text, _NONTEXT, _H2
        from app.core.http_client import get_client
        try:
            target = url if url.lower().startswith("http") else "https://" + url
            r = get_client().get(target, timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; Agentra-SEO/1.0)"},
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

    # ── AI visibility: what the engines actually say ────────────────────────────

    def _ai_competitors(self, args: dict) -> list[str]:
        given = [str(c).strip() for c in (args.get("competitors") or []) if str(c).strip()]
        if given:
            return given[:8]
        try:
            from app.repositories.search_config_repository import SearchConfigRepository
            cfg = SearchConfigRepository().get(self.company_id) or {}
            return [str(c).strip() for c in (cfg.get("competitors") or []) if str(c).strip()][:8]
        except Exception:
            return []

    def _buyer_questions(self, count: int, competitors: list[str]) -> list[str]:
        """Questions a buyer would type BEFORE they know us - which is the whole test.
        A question naming us measures nothing; one naming a competitor is fine, buyers
        ask 'alternatives to X'."""
        topic = self._own_topic()
        if not topic:
            return []
        name = (self._company_record().get("name") or "").strip()
        data = self.llm_json(
            f"Write {count} questions a potential buyer would type into ChatGPT or Perplexity "
            "while looking for a product or service like the one described. Mix: 'best X for Y', "
            "'how do I solve <problem>', 'X vs Y', 'alternatives to <competitor>', and questions "
            "naming the buyer's situation. Plain buyer wording, no marketing language. "
            f"NEVER include the company's own name ({name!r}). "
            'Return JSON: {"questions": ["..."]}',
            f"What the company sells: {topic}\nCompetitors: {', '.join(competitors) or 'unknown'}",
            max_tokens=1500)
        qs = [str(q).strip() for q in (data or {}).get("questions") or [] if str(q).strip()]
        if name:
            qs = [q for q in qs if name.lower() not in q.lower()]
        return qs[:count]

    def _ai_visibility_scan(self, args: dict):
        from app.services.seo import ai_visibility_service as av
        on, off = av.connected_engines()
        if not on:
            return self._err("ai_visibility_scan",
                             "No AI engine is connected - none of the provider keys are set.")
        name = (self._company_record().get("name") or "").strip()
        if not name:
            return self._err("ai_visibility_scan", "No company name on file to look for in the answers.")
        competitors = self._ai_competitors(args)
        questions = [str(q).strip() for q in (args.get("questions") or []) if str(q).strip()][:30]
        if not questions:
            count = max(5, min(int(args.get("count") or 15), 30))
            questions = self._buyer_questions(count, competitors)
        if not questions:
            return self._err("ai_visibility_scan",
                             "Nothing on file says what this company sells, so there are no buyer "
                             "questions to ask. Ask what the business sells.")

        result = av.scan(questions, name, self._known_domain(), competitors)

        import json
        mem = self._memory
        before = {}
        for row in mem.get_by_type(self.company_id, "ai_visibility_scan", limit=1):
            try:
                before = json.loads(str(row.get("content") or "").split(": ", 1)[-1]).get("mention_rate") or {}
            except Exception:
                before = {}
        try:
            mem.save(company_id=self.company_id, memory_type="ai_visibility_scan",
                     title="AI visibility scan", content=av.snapshot(result),
                     source=f"agent:{self.ROLE}", department_id=self._dept_id, agent_id=self._agent_id)
        except Exception as e:
            log.warning(f"ai visibility snapshot not saved: {e}")

        rows = []
        for eng, v in result["engines"].items():
            if not v.get("answered"):
                rows.append([eng, "failed", "", "", ""])
                continue
            was = before.get(eng)
            change = "" if was is None else f"{v['mention_rate'] - was:+d} pts"
            rows.append([eng + ("" if v["web_search"] else " (no web search)"),
                         f"{v['mention_rate']}%", v["avg_position"] or "-",
                         v["our_site_cited"], change])
        for eng in off:
            rows.append([eng, "not connected", "", "", ""])
        self._publish_table(f"AI visibility - {name}",
                            ["engine", "mentions us", "avg position", "our site cited", "vs last scan"], rows)
        if result["gaps"]:
            self._publish_table(f"AI visibility gaps - {name}", ["question", "engines named instead"],
                                [[g["question"], ", ".join(g["competitors_named"])] for g in result["gaps"][:15]])
        rates = ", ".join(f"{e} {v['mention_rate']}%" for e, v in result["engines"].items() if v.get("answered"))
        self._auto_save(f"AI visibility scan, {len(questions)} buyer questions: {rates}; "
                        f"{len(result['gaps'])} questions where a competitor is named and we are not")
        return (
            {"success": True, **{k: v for k, v in result.items() if k != "answers"},
             "previous_mention_rate": before or None,
             "sample_answers": [{k: v for k, v in a.items() if k != "_text"}
                                for a in result["answers"] if "error" not in a][:6],
             "instruction": "Report per engine: how often it names us, where, and the change since "
                            "the last scan. Name the competitors taking our place and the top gaps, "
                            "and say what content would close each - those are work for the content "
                            "team. Engines listed as not connected were NOT asked: say so, never "
                            "report them as 0%. An engine without web search answers from memory."},
            {"type": "ai_visibility_scan", "agent": self.ROLE},
        )

    def _ai_crawler_check(self, args: dict):
        url, err = self._resolve_url(args)
        if err:
            return err
        from app.services.seo.ai_visibility_service import crawler_check
        r = crawler_check(url)
        rows = [[c["agent"], c["purpose"], "BLOCKED" if c["blocked"] else "allowed"] for c in r["crawlers"]]
        self._publish_table(f"AI crawler access - {r['site']}", ["crawler", "used for", "robots.txt"], rows)
        blocked = [c["agent"] for c in r["crawlers"] if c["blocked"]]
        self._auto_save(f"AI crawler check for {r['site']}: blocked {', '.join(blocked) or 'none'}; "
                        f"llms.txt {'present' if r['llms_txt'] else 'missing'}")
        return (
            {"success": True, **r, "blocked": blocked,
             "instruction": "Say which AI crawlers are blocked and what each block costs: a blocked "
                            "search or browsing agent means that engine cannot cite the site at all; "
                            "a blocked training crawler only affects what future models learn. Note "
                            "a missing llms.txt, and a homepage with almost no text without "
                            "JavaScript, which most AI crawlers see as empty."},
            {"type": "ai_crawler_check", "url": r["site"], "agent": self.ROLE},
        )

    @staticmethod
    def _same_domain_links(base: str, base_host: str, limit: int = 20) -> list[str]:
        """Internal links found on the homepage - a fallback page list when the sitemap
        points elsewhere. Same host only, no fragments or asset files."""
        from urllib.parse import urljoin, urlparse
        from app.core.http_client import get_client
        try:
            r = get_client().get(base, timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; Agentra-SEO/1.0)"},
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

    def analyze_content_opportunities(self, url: str) -> dict:
        """Search intent, unanswered questions and expansion gaps for one page - as data.

        All three come from a SINGLE LLM read of the fetched page. They are three views of
        the same question ("what is this page for, and what is it missing?"), so asking
        three times would pay three times for one answer.

        Honesty constraint that shapes the whole prompt: we have no People-Also-Ask feed
        and no keyword tool here, so the questions are DERIVED from the page's own subject,
        not observed search data. They are labelled as suggestions everywhere they surface
        - presenting them as real search demand would be exactly the invented-numbers
        failure this codebase keeps guarding against.
        """
        text = self._fetch_page_text(url, cap=9000)
        if not text or len(text) < 120:
            return {"error": f"Could not read enough text from {url}."}
        data = self._llm_json_ctx(
            "Read OUR PAGE below and answer three things about it.\n"
            "1. intent: the dominant search intent this page SERVES - exactly one of "
            "informational / commercial / transactional / navigational - plus one line of "
            "evidence quoting the page, and whether the page's content actually matches "
            "that intent or is confused between two.\n"
            "2. missing_questions: questions a reader with that intent would expect this "
            "page to answer, that it does NOT answer. Base them on the page's own subject "
            "matter. Do not invent statistics or claim search volume.\n"
            "3. expansion: concrete sections or subtopics that would make the page more "
            "complete, each with a reason tied to something actually on (or absent from) "
            "the page.\n"
            'Return JSON: {"intent": {"type": str, "evidence": str, "match": str}, '
            '"missing_questions": [{"question": str, "why": str}], '
            '"expansion": [{"section": str, "why": str}]}',
            evidence=f"OUR PAGE ({url}):\n{text}",
            recall_query=f"content opportunities {url}",
            max_tokens=2000,
        )
        if not isinstance(data, dict) or not data.get("intent"):
            return {"error": "no analysis returned"}
        return {"url": url, **data}

    def _content_opportunity_sections(self, url: str) -> list[dict]:
        """Search intent, unanswered questions and expansion gaps as deep-dive sections."""
        try:
            d = self.analyze_content_opportunities(url)
        except Exception as e:
            log.warning(f"content opportunities skipped for {url}: {e}")
            return []
        if not d or d.get("error"):
            return []
        out: list[dict] = []

        intent = d.get("intent") or {}
        if intent.get("type"):
            out.append({
                "heading": "Search intent", "icon": "🎯", "accent": "violet",
                "note": "The intent this page serves, judged from its own copy.",
                "table": {"headers": ["Signal", "Reading"], "rows": [
                    ["Dominant intent", str(intent.get("type") or "")],
                    ["Evidence on page", str(intent.get("evidence") or "")],
                    ["Content matches intent?", str(intent.get("match") or "")],
                ]},
            })

        qs = [q for q in (d.get("missing_questions") or []) if q.get("question")]
        if qs:
            out.append({
                "heading": "Unanswered questions (suggested FAQs)", "icon": "❓", "accent": "amber",
                "note": ("Derived from this page's own subject matter - not People-Also-Ask "
                         "data, which we do not have here. Treat as candidates to validate, "
                         "not measured search demand."),
                "table": {"headers": ["Question the page does not answer", "Why it matters"],
                          "rows": [[str(q.get("question")), str(q.get("why") or "")] for q in qs[:12]]},
            })

        ex = [e for e in (d.get("expansion") or []) if e.get("section")]
        if ex:
            out.append({
                "heading": "Content expansion opportunities", "icon": "➕", "accent": "green",
                "note": "Sections that would make the page more complete for its intent.",
                "table": {"headers": ["Add", "Why"],
                          "rows": [[str(e.get("section")), str(e.get("why") or "")] for e in ex[:12]]},
            })
        return out

    def analyze_entities(self, url: str) -> dict:
        """Entities on a page, as DATA - no publishing. Same split as
        analyze_content_quality: one analysis, deliverable either as its own report or as
        a section inside the audit.

        Runs the existing entity tool and reads its cached result rather than duplicating
        the fetch-and-extract logic, so there is one implementation to keep correct. The
        tool publishes its own table when called directly; that is harmless here and
        cheaper than a second fetch plus a second LLM pass over the same page.
        """
        try:
            out, _ = self._entity_analysis({"url": url})
        except Exception as e:
            log.warning(f"entity analysis failed for {url}: {e}")
            return {"error": str(e)}
        if isinstance(out, dict) and out.get("error"):
            return {"error": out["error"]}
        cached = getattr(self, "_entity_cache", None) or {}
        if not cached.get("our_entities"):
            return {"error": "no entities extracted"}
        return cached

    def _entity_section(self, url: str) -> dict | None:
        """Entity coverage shaped as a deep-dive section. None when nothing was extracted -
        an empty entity table teaches the reader nothing."""
        data = self.analyze_entities(url)
        if not data or data.get("error"):
            return None
        ours = data.get("our_entities") or []
        gaps = data.get("gap_entities") or []
        compared = data.get("compared") or []
        rows = [[str(e.get("entity") or ""), str(e.get("type") or ""),
                 str(e.get("salience") or ""), "covered"] for e in ours[:15]]
        rows += [[str(e.get("entity") or ""), str(e.get("type") or ""),
                  str(e.get("seen_on") or ""), "MISSING - competitor covers it"] for e in gaps[:10]]
        if not rows:
            return None
        # Name the competitors the gaps were measured against. "Competitor covers it" with
        # no competitor named is a claim the reader cannot check and we cannot support.
        note = (f"{len(ours)} entit(ies) found on the page"
                + (f", {len(gaps)} covered by {', '.join(compared)} but missing here - those "
                   "are concrete additions for the next revision." if gaps and compared else
                   ". No competitor was fetched in this run, so there is no gap list: pass "
                   "competitors to compare against."))
        return {
            "heading": "Entity coverage",
            "icon": "🔎",
            "accent": "blue",
            "note": note,
            "table": {"headers": ["Entity", "Type", "Salience / seen on", "Status"], "rows": rows},
        }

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

        from app.services.seo.seo_audit_service import SeoAuditService, _text, _NONTEXT
        from app.core.http_client import get_client
        svc = SeoAuditService()

        def _page_text(u: str) -> str:
            try:
                target = u if u.lower().startswith("http") else "https://" + u
                r = get_client().get(target, timeout=15,
                                     headers={"User-Agent": "Mozilla/5.0 (compatible; Agentra-SEO/1.0)"},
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
            # The gap field is only offered when competitor pages were actually fetched.
            # Left in the schema with nothing to compare against, the model filled it
            # anyway - Content Marketing, Email Marketing, PPC "covered by competitors" -
            # and the report presented invented rivals' coverage as observed fact.
            + ("Also list entities that appear in the COMPETITOR pages but NOT in ours; "
               "those are coverage gaps.\n" if comp_text else "")
            + "Return JSON: {\"our_entities\": [{\"entity\": str, \"type\": str, "
              "\"salience\": str (primary/secondary/mention)}], "
            + ("\"gap_entities\": [{\"entity\": str, \"type\": str, \"seen_on\": str}], "
               if comp_text else "")
            + "\"assessment\": str}",
            evidence=f"OUR PAGE ({url}):\n{our_text}" + comp_text,
            recall_query=f"entities {topic or url}",
            max_tokens=2200,
        )
        ours = data.get("our_entities") or []
        # Nothing was compared, so nothing can be a gap against a competitor - whatever
        # came back is dropped rather than relabelled.
        gaps = (data.get("gap_entities") or []) if comp_text else []
        if not ours:
            return self._empty_llm("entity_analysis")

        # Cached so the deep dive can fold these in without paying for a second fetch and
        # a second LLM read of the same page - see analyze_entities().
        self._entity_cache = {"url": url, "our_entities": ours, "gap_entities": gaps,
                              "compared": [str(c) for c in competitors] if comp_text else [],
                              "assessment": data.get("assessment")}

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
