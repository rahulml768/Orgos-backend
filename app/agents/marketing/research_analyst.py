"""
Research Analyst (Morgan) - evidence executor with structured reports and file deliverables.

Uses ResearchEngine for dynamic planning/gathering/synthesis (no static query maps).
Every major tool publishes markdown + JSON + CSV artifacts, not chat-only output.
"""

from __future__ import annotations

import re
from typing import Any

from app.agents.base import EmployeeAgent, tool, llm, GROQ_TEMPERATURE_CHAT
from app.agents.marketing.research_engine import ResearchEngine
from app.agents.marketing.schemas import ComparisonMatrixReport, CompetitorDossierReport
from app.services.content.competitor_domain_resolver import CompetitorDomainResolver
from app.repositories.integration_repository import IntegrationRepository
from app.utils.provider_utils import is_provider_connected
from app.core.logger import get_logger

log = get_logger(__name__)

# CRM providers the analyst can push leads to once connected via Pipedream.
_CRM_PROVIDERS = ("hubspot", "salesforce", "zoho_crm")

#: A capitalised name in a request ("...how are we different from <Rival> and <Rival>?").
_NAME = re.compile(r"\b[A-Z][A-Za-z0-9]{3,}\b")
#: Words that start a request or a question and are never a company.
_NOT_A_NAME = frozenset({
    "what", "when", "where", "which", "while", "with", "this", "that", "these", "those", "there",
    "they", "their", "your", "make", "find", "write", "create", "plan", "show", "tell", "give",
    "compare", "research", "please", "also", "then", "from", "into", "about", "main", "best",
    "draft", "build", "list", "help", "could", "would", "should", "does", "have",
})


def sites_while_search_is_down(company_id: str, named: list[str], ours: str, about: str) -> dict:
    """Name -> own host for the companies a piece of research is about, found without search.

    Search refused, research on two named rivals came back as "I cannot verify these
    companies exist" or a comparison with one row, ours. Their sites are one request away.
    Competitors already on file are used as they are; a named one is found by visiting it.
    """
    from app.services.content.competitor_domain_resolver import _normalize_host, probe_own_site
    sites: dict[str, str] = {}
    try:
        from app.repositories.search_config_repository import SearchConfigRepository
        for c in (SearchConfigRepository().get(company_id) or {}).get("competitors") or []:
            host = _normalize_host(c if str(c).startswith("http") else f"https://{c}")
            if host and "." in host:
                sites[host] = host
    except Exception as e:  # noqa: BLE001
        log.debug(f"competitors on file not read: {e}")
    ours = (ours or "").lower()
    for name in dict.fromkeys(n.strip() for n in named if n and n.strip()):
        if len(sites) >= 5:
            break
        if (ours and ours in name.lower()) or name.lower() in _NOT_A_NAME:
            continue
        if any(name.lower().replace(" ", "") in h for h in sites.values()):
            continue
        host = probe_own_site(name, about)
        if host:
            sites[name] = host
    return sites


#: A link a reply cites: a full address, or one written from "www.".
_LINK = re.compile(r"(?:https?://|\bwww\.)[^\s)\]>\"'`*<|]+", re.I)


def _page(link: str) -> tuple[str, str]:
    """(host without www., path without its trailing slash), so one page written two ways is one page."""
    from urllib.parse import urlparse
    url = link.strip().rstrip(".,;:")
    url = url if re.match(r"https?://", url, re.I) else "https://" + url
    try:
        parsed = urlparse(url)
    except ValueError:
        return "", ""
    host = (parsed.hostname or "").lower()
    return host[4:] if host.startswith("www.") else host, parsed.path.rstrip("/").lower()


def unread_sources(text: str, read: str) -> list[str]:
    """The pages a reply cites that nothing in this run returned.

    Measured: a competitor brief listed four sources "accessed" that day, said its facts were
    "taken directly from each company's live website", and was marked done. The run had made
    two web searches and opened no page; two of the four addresses do not exist, and a third
    belongs to another company with the same name. A site's home page counts as read when
    what was read names the site."""
    seen = {_page(m.group(0)) for m in _LINK.finditer(read or "")}
    named = (read or "").lower()
    out: list[str] = []
    for m in _LINK.finditer(text or ""):
        host, path = _page(m.group(0))
        if not host or (host, path) in seen or (not path and host in named):
            continue
        if m.group(0) not in out:
            out.append(m.group(0))
    return out


class ResearchAnalyst(EmployeeAgent):
    ROLE = "research_analyst"
    # Their work names people to reach - see EmployeeAgent._NAMES_PEOPLE.
    _NAMES_PEOPLE = True

    def __init__(self, company_id: str, node: dict, *, depth: int = 0):
        super().__init__(company_id, node, depth=depth)
        # IMPORTED HERE, NOT AT MODULE LEVEL, and it is not a style choice.
        #
        # research_deliverable_service imports marketing.schemas, which runs
        # marketing/__init__, which imports this module, which imported the service - a
        # cycle. It resolved silently as long as something imported the agents package
        # FIRST, which the running app always does, so everything worked.
        #
        # Everything except the one caller that reaches the service directly: the
        # proactive review's gather of "what we've produced lately". That import landed
        # mid-cycle, raised, and was caught and logged at debug as "recent work gather
        # skipped" - so the daily review ran every morning with the entire shelf of the
        # company's own finished work missing from its signals, and reported on the inbox
        # because the inbox was all it could see.
        from app.services.analytics.research_deliverable_service import (
            ResearchDeliverableService,
        )

        self._deliverables = ResearchDeliverableService()
        self._integrations = IntegrationRepository()
        self._artifacts: list[dict] = []
        self._engine = ResearchEngine(
            company_id,
            search_fn=self._search_query,
            news_fn=self._news_rows,
            memory_fn=self._memory_rows,
        )

    # ── Role framing ──────────────────────────────────────────────────────────

    def _role_brief(self) -> str:
        return (
            "AS RESEARCH ANALYST you are an executor, not a chatbot.\n"
            "WORKFLOW:\n"
            "1) recall relevant past research before starting.\n"
            "2) Use your research tools - they produce a real, sourced REPORT FILE, plus data "
            "and spreadsheet exports.\n"
            "3) save_learning for durable facts the marketing team must remember.\n"
            "4) THE REPORT FILE IS THE DELIVERABLE, NOT YOUR MESSAGE. Your final reply is a "
            "short hand-back: what was produced, a couple of headline points taken verbatim "
            "from the tool's output, and the file name. Never retype the report into chat - a "
            "prose retelling always drifts into numbers and dates you filled in yourself, and "
            "it reads to the founder exactly like the researched version.\n"
            "RULES:\n"
            "- Never invent exact revenue, market share, pricing, headcount or dates - only "
            "evidence-backed claims. If a tool did not return a figure, you do not have it.\n"
            "- Tag confidence honestly; list gaps when sources are thin.\n"
            "- You do NOT set strategy, launch campaigns, or write final ad copy - you deliver evidence."
        )

    # ── Tools ─────────────────────────────────────────────────────────────────

    def _capability_families(self) -> dict:
        """Reese-style scoping for a 23-tool research desk: group by the JOB, open the
        family the task needs, keep the rest one open_toolkit call away. Grouped by what
        the founder asked for, not by tool name, and a tool that does two jobs is listed
        in both families so scoping never hides the right one."""
        return {
            "INVESTIGATE": (
                "answering a research question with synthesis - market, competitors, a "
                "claim, a comparison, a trend, pricing, a feature, market size, or what "
                "users are saying, worked up into findings",
                ("research_brief", "competitor_dossier", "verify_claim", "compare_matrix",
                 "track_trend", "swot_analysis", "feature_research", "pricing_research",
                 "market_sizing", "user_feedback_themes"),
            ),
            "SOURCES": (
                "pulling the raw content out of ONE specific source to work from - a web "
                "page, a PDF, a YouTube video, a Reddit search or thread, an uploaded "
                "spreadsheet",
                ("scrape_website", "read_pdf", "youtube_transcript", "reddit_search",
                 "reddit_thread", "analyze_spreadsheet"),
            ),
            "LEADS": (
                "building a prospect pipeline - find target companies, turn them into "
                "named contacts, enrich them, clean the list and push it to the CRM or a "
                "table",
                # export_table is the deliverable for a leads list AND for any report table.
                ("find_leads", "find_contacts_at_company", "enrich_lead", "dedupe_data",
                 "push_leads_to_crm", "export_table"),
            ),
            "REPORTS": (
                "assembling a deliverable from research already done - the periodic roll-up, "
                "an exported table, a comparison grid",
                ("research_report", "export_table", "compare_matrix"),
            ),
        }

    def _extra_tools(self) -> list:
        return [
            tool(
                "research_brief",
                "Research brief on a question, a market or several companies: executive summary, "
                "cited findings, confidence levels, gaps and recommended actions. Publishes "
                "report.md + data.json + findings.csv.",
                {
                    "topic": {"type": "string"},
                    "questions": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "2-5 specific questions to investigate",
                    },
                    "context": {
                        "type": "string",
                        "description": "Optional: product, ICP, geography, competitors, constraints as text",
                    },
                },
                ["topic"],
            ),
            tool(
                "competitor_dossier",
                "Deep single-competitor profile: positioning, pricing signals, channels, moves, "
                "strengths/weaknesses, counter-moves. Auto-resolves the competitor's official domains "
                "(from company trusted_sources + live discovery) for a whitelisted evidence pass first. "
                "Publishes report.md + data.json + findings.csv.",
                {
                    "competitor": {"type": "string"},
                    "focus": {
                        "type": "string",
                        "description": "What aspect to emphasise (e.g. pricing, GTM, India market)",
                    },
                    "context": {"type": "string", "description": "Any extra context as text"},
                },
                ["competitor"],
            ),
            tool(
                "verify_claim",
                "Fact-check a specific claim against live evidence. Returns verdict "
                "(verified/unverified/inconclusive) and whether safe to cite. Publishes report.md + data.json.",
                {"claim": {"type": "string"}, "context": {"type": "string", "description": "Extra context"}},
                ["claim"],
            ),
            tool(
                "compare_matrix",
                "Side-by-side table of 2-6 named options, for a job that asks to compare them with "
                "each other (competitors, channels, vendors). A brief or a list about several "
                "companies is research_brief. Publishes report.md + comparison.xlsx (Excel) + data.json.",
                {
                    "title": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"}},
                    "criteria": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Dimensions to compare on",
                    },
                    "context": {"type": "string", "description": "Extra context"},
                },
                ["title", "options"],
            ),
            tool(
                "track_trend",
                "Track how a topic is evolving using the company's trusted news feed + past "
                "research. Returns the current state, what's new/changed, and the so-what for us.",
                {"topic": {"type": "string"}, "days": {"type": "integer"}},
                ["topic"],
            ),
            tool(
                "find_leads",
                "Prospect a list of target companies matching an ideal-customer profile from live "
                "web evidence. Publishes a leads table (Excel + CSV). Describe the ICP precisely.",
                {"icp": {"type": "string"}, "count": {"type": "integer"},
                 "market": {"type": "string"}},
                ["icp"],
            ),
            tool(
                "find_contacts_at_company",
                "Turn a target company into people you can actually email - names, roles and "
                "verified addresses - and put them into the leads pipeline. Needs Apollo or "
                "Hunter connected. Use after find_leads: that gives companies, this gives humans.",
                {"company_name": {"type": "string"},
                 "domain": {"type": "string", "description": "Company website, e.g. acme.com"},
                 "titles": {"type": "array", "items": {"type": "string"},
                            "description": "Roles worth contacting, e.g. ['Head of Marketing','CMO']"},
                 "limit": {"type": "integer", "description": "How many people, default 3"},
                 "save_to_pipeline": {"type": "boolean",
                                      "description": "Save them as leads so sales can work them. "
                                                     "Default true."}},
                ["company_name"],
            ),
            tool(
                "enrich_lead",
                "Enrich one company with firmographics (what they do, size signals, industry, "
                "HQ/markets, website) from live evidence. Returns a structured profile.",
                {"company": {"type": "string"}},
                ["company"],
            ),
            tool(
                "dedupe_data",
                "Clean a gathered list: remove near-duplicate / fuzzy-matching entries and report "
                "what was merged. Use before exporting leads or building a list.",
                {"items": {"type": "array", "items": {"type": "string"}}},
                ["items"],
            ),
            tool(
                "export_table",
                "Export rows as a downloadable Excel + CSV table. If Google Sheets is connected it "
                "is also queued to sync there (needs human approval); otherwise the Excel file is "
                "the deliverable.",
                {"title": {"type": "string"},
                 "headers": {"type": "array", "items": {"type": "string"}},
                 "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}}},
                ["title", "headers", "rows"],
            ),
            tool(
                "push_leads_to_crm",
                "Send gathered leads to the connected CRM (HubSpot/Salesforce/Zoho). External write, "
                "so it is routed through human approval. If no CRM is connected, it tells the user to "
                "connect one.",
                {"leads": {"type": "array", "items": {"type": "object", "properties": {
                    "name": {"type": "string"}, "email": {"type": "string"},
                    "company": {"type": "string"}, "source": {"type": "string"}}}}},
                ["leads"],
            ),
            tool(
                "scrape_website",
                "Read the full main content of a specific web page by URL - the actual article "
                "text, not a search snippet. Use when you have a URL and need what the page really "
                "says (a competitor page, a doc, a blog post, a pricing page). Strips nav/ads/"
                "boilerplate. If the URL is a PDF it is read as one. Returns the page text to work "
                "from and cite. Note: pages that render entirely in JavaScript (some web apps) may "
                "have no readable server-side content.",
                {"url": {"type": "string", "description": "Full http(s) URL of the page to read"}},
                ["url"],
            ),
            tool(
                "read_pdf",
                "Extract the text of a PDF from its URL - reports, whitepapers, filings, research "
                "papers, spec sheets. Returns the text (with page markers) to analyse, quote and "
                "cite. Scanned/image-only PDFs have no extractable text (that would need OCR).",
                {"url": {"type": "string", "description": "Full http(s) URL of the PDF"}},
                ["url"],
            ),
            tool(
                "analyze_spreadsheet",
                "Run an EXACT computation on an uploaded spreadsheet (CSV/Excel) using its "
                "file_id from the data profile in the conversation. Use this for any number the "
                "profile doesn't already give - a per-group total, a filtered count, a ranking, "
                "a correlation - instead of estimating from the sample rows. Column names must "
                "match the profile exactly.",
                {
                    "file_id": {"type": "string", "description": "file_id shown in the spreadsheet profile"},
                    "operation": {
                        "type": "string",
                        "enum": ["summary", "value_counts", "aggregate", "filter_count", "top", "correlation"],
                        "description": (
                            "summary=describe numeric cols; value_counts=freq of a column's "
                            "values; aggregate=sum/mean/min/max/count (optionally per group_by); "
                            "filter_count=how many rows match a condition; top=highest/lowest N "
                            "rows by a column; correlation=numeric column correlations"
                        ),
                    },
                    "column": {"type": "string", "description": "target column (aggregate/value_counts/filter_count/top)"},
                    "group_by": {"type": "string", "description": "aggregate: column to group by (optional)"},
                    "agg": {"type": "string", "description": "aggregate: sum|mean|min|max|count"},
                    "op": {"type": "string", "description": "filter_count: > < >= <= == != contains"},
                    "value": {"type": "string", "description": "filter_count: value to compare against"},
                    "n": {"type": "integer", "description": "top: how many rows"},
                    "ascending": {"type": "boolean", "description": "top: true = lowest first"},
                    "top": {"type": "integer", "description": "value_counts: how many values"},
                },
                ["file_id", "operation"],
            ),
            tool(
                "youtube_transcript",
                "Get the full transcript of a YouTube video from its URL - a talk, product "
                "demo, competitor webinar, interview, tutorial. Returns the spoken text to "
                "summarise, quote and cite. Videos with captions disabled have no transcript.",
                {"url": {"type": "string", "description": "YouTube video URL or 11-char id"}},
                ["url"],
            ),
            tool(
                "reddit_search",
                "Search Reddit for what real users are saying - pain points, product "
                "sentiment, tool comparisons, market signals. Optionally scope to a subreddit. "
                "Returns posts with scores and comment counts.",
                {"query": {"type": "string"},
                 "subreddit": {"type": "string", "description": "optional, e.g. SaaS, startups"},
                 "sort": {"type": "string", "enum": ["relevance", "hot", "top", "new", "comments"]},
                 "limit": {"type": "integer"}},
                ["query"],
            ),
            tool(
                "reddit_thread",
                "Read one Reddit thread in full - the post plus its top comments - from its "
                "URL. Use after reddit_search to go deep on a discussion that matters.",
                {"url": {"type": "string", "description": "Reddit thread URL (…/comments/…)"},
                 "top_comments": {"type": "integer"}},
                ["url"],
            ),
            tool(
                "swot_analysis",
                "Build a SWOT (Strengths, Weaknesses, Opportunities, Threats) for us or a named "
                "company, grounded in live research and any competitor work on file - each point "
                "tied to what the research actually shows, not a generic template. Use before a "
                "strategy or positioning decision.",
                {"subject": {"type": "string", "description": "Company/product to analyse (us or a competitor)"},
                 "market": {"type": "string"}, "competitors": {"type": "array", "items": {"type": "string"}}},
                ["subject"],
            ),
            tool(
                "feature_research",
                "Research a feature idea before building it: which competitors have it, what their "
                "version includes, the table-stakes vs differentiating capabilities, and gaps to "
                "exploit. From live research of real products. Use when the CEO is weighing whether "
                "/ how to build something.",
                {"feature": {"type": "string"}, "competitors": {"type": "array", "items": {"type": "string"}}},
                ["feature"],
            ),
            tool(
                "pricing_research",
                "Compare competitor pricing in a structured table: plan tiers, monthly price, free "
                "trial, enterprise/API pricing - pulled from their real pricing pages. Cites where "
                "each figure came from; marks anything not publicly listed as 'not disclosed' "
                "rather than guessing a number.",
                {"competitors": {"type": "array", "items": {"type": "string"}}, "product_type": {"type": "string"}},
                ["competitors"],
            ),
            tool(
                "user_feedback_themes",
                "Aggregate what users actually say about a product/topic into themes: top pain "
                "points, most-requested features, common complaints - mined from real Reddit, "
                "review-site and forum discussion. Every theme is backed by what was found; says "
                "when the signal is thin rather than inventing demand.",
                {"topic": {"type": "string"}, "sources": {"type": "array", "items": {"type": "string"},
                          "description": "Optional: reddit, g2, capterra, youtube"}},
                ["topic"],
            ),
            tool(
                "market_sizing",
                "Find the market size (TAM/SAM/SOM) and growth for a market - from PUBLISHED "
                "figures found via research, each CITED to its source. Never fabricates a number: "
                "where no credible figure exists it says so and gives the reasoning bounds "
                "instead. Use for a market-opportunity or fundraising input.",
                {"market": {"type": "string"}, "geography": {"type": "string"}},
                ["market"],
            ),
            tool(
                "research_report",
                "The periodic research roll-up for the founder: what the research surfaced lately - "
                "new competitors, new trends, feature/opportunity findings - aggregated from the "
                "research actually produced (not re-run), with recommendations. Says plainly when "
                "little was researched rather than padding the report. Use for a weekly/monthly "
                "research digest.",
                {"period_days": {"type": "integer", "description": "Look-back window, default 7"}},
                [],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        handlers = {
            "research_brief": self._tool_research_brief,
            "competitor_dossier": self._tool_competitor_dossier,
            "verify_claim": self._tool_verify_claim,
            "compare_matrix": self._tool_compare_matrix,
            "track_trend": self._tool_track_trend,
            "find_leads": self._tool_find_leads,
            "find_contacts_at_company": self._tool_find_contacts_at_company,
            "enrich_lead": self._tool_enrich_lead,
            "dedupe_data": self._tool_dedupe_data,
            "export_table": self._tool_export_table,
            "push_leads_to_crm": self._tool_push_leads_to_crm,
            "scrape_website": self._tool_scrape_website,
            "read_pdf": self._tool_read_pdf,
            "analyze_spreadsheet": self._tool_analyze_spreadsheet,
            "youtube_transcript": self._tool_youtube_transcript,
            "reddit_search": self._tool_reddit_search,
            "reddit_thread": self._tool_reddit_thread,
            "swot_analysis": self._tool_swot_analysis,
            "feature_research": self._tool_feature_research,
            "pricing_research": self._tool_pricing_research,
            "user_feedback_themes": self._tool_user_feedback_themes,
            "market_sizing": self._tool_market_sizing,
            "research_report": self._tool_research_report,
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

    def _tool_youtube_transcript(self, args: dict):
        url = (args.get("url") or "").strip()
        if not url:
            return {"error": "url required"}, {"type": "error", "tool": "youtube_transcript"}
        from app.services.content.social_research_service import youtube_transcript
        res = youtube_transcript(url)
        if not res.get("success"):
            return ({"success": False, "error": res.get("error"),
                     "instruction": "Tell the user why the video couldn't be read, in one "
                     "line. Do NOT invent what it said."},
                    {"type": "error", "tool": "youtube_transcript", "url": url[:120]})
        mins = round((res.get("duration_seconds") or 0) / 60)
        return ({"success": True, "video_id": res.get("video_id"),
                 "length_minutes": mins, "content": res.get("text"),
                 "instruction": "This is the real spoken transcript. Summarise / quote from "
                 "it and cite the video. Quote nothing that isn't here."},
                {"type": "youtube_read", "url": url[:160], "agent": self.ROLE})

    def _tool_reddit_search(self, args: dict):
        query = (args.get("query") or "").strip()
        if not query:
            return {"error": "query required"}, {"type": "error", "tool": "reddit_search"}
        from app.services.content.social_research_service import reddit_search
        res = reddit_search(query, subreddit=(args.get("subreddit") or ""),
                            sort=(args.get("sort") or "relevance"),
                            limit=int(args.get("limit") or 10))
        if not res.get("success"):
            act = ({"type": "connect_tool_suggestion", "provider": "reddit",
                    "reason": "to search Reddit discussions", "agent": self.ROLE}
                   if res.get("needs_setup")
                   else {"type": "error", "tool": "reddit_search"})
            return ({"success": False, "error": res.get("error"),
                     "instruction": "Relay this to the user plainly; do not invent Reddit "
                     "results."}, act)
        posts = res.get("posts") or []
        # Sort by score (upvotes) so "most upvoted" is a real ranking, not something the
        # LLM has to eyeball from an unordered list - score is None on the no-API fallback
        # path, which sorts last rather than crashing the comparison.
        ranked = sorted(posts, key=lambda p: p.get("score") if p.get("score") is not None else -1, reverse=True)
        most_upvoted = ranked[0] if ranked and ranked[0].get("score") is not None else None
        return ({"success": True, "query": query, "posts": ranked,
                 "most_upvoted": most_upvoted, "note": res.get("note"),
                 "instruction": "Group into Positive and Negative sentiment themes - each theme "
                 "naming which post(s) support it and their link. Call out the most-upvoted post "
                 "by name. Use reddit_thread to go deeper on any one. Every theme must trace back "
                 "to a real post above - do not summarise sentiment you can't point to."},
                {"type": "reddit_searched", "query": query[:100], "agent": self.ROLE})

    def _tool_reddit_thread(self, args: dict):
        url = (args.get("url") or "").strip()
        if not url:
            return {"error": "url required"}, {"type": "error", "tool": "reddit_thread"}
        from app.services.content.social_research_service import reddit_thread
        res = reddit_thread(url, top_comments=int(args.get("top_comments") or 15))
        if not res.get("success"):
            act = ({"type": "connect_tool_suggestion", "provider": "reddit",
                    "reason": "to read Reddit threads", "agent": self.ROLE}
                   if res.get("needs_setup")
                   else {"type": "error", "tool": "reddit_thread"})
            return ({"success": False, "error": res.get("error"),
                     "instruction": "Relay this plainly; do not invent the discussion."}, act)
        return ({"success": True, "thread": res,
                 "instruction": "Summarise the post and what the top comments actually say "
                 "(agreement, pushback, useful detail). Cite the thread."},
                {"type": "reddit_read", "url": url[:160], "agent": self.ROLE})

    def _tool_analyze_spreadsheet(self, args: dict):
        file_id = (args.get("file_id") or "").strip()
        operation = (args.get("operation") or "").strip()
        if not file_id or not operation:
            return ({"error": "file_id and operation required"},
                    {"type": "error", "tool": "analyze_spreadsheet"})
        params = {k: args[k] for k in
                  ("column", "group_by", "agg", "op", "value", "n", "ascending", "top")
                  if args.get(k) is not None}
        from app.services.analytics.spreadsheet_service import analyze
        res = analyze(file_id, operation, params)
        if not res.get("success"):
            return ({"success": False, "error": res.get("error"),
                     "instruction": "Tell the user what went wrong in one line; do not "
                     "invent a number."},
                    {"type": "error", "tool": "analyze_spreadsheet"})
        return ({"success": True, "result": res,
                 "instruction": "This is an exact pandas result - state it directly and, "
                 "where useful, say what it means."},
                {"type": "spreadsheet_analyzed", "operation": operation, "agent": self.ROLE})

    def _tool_scrape_website(self, args: dict):
        url = (args.get("url") or "").strip()
        if not url:
            return {"error": "url required"}, {"type": "error", "tool": "scrape_website"}
        from app.services.content.web_content_service import scrape_url
        res = scrape_url(url)
        if not res.get("success"):
            return ({"success": False, "error": res.get("error"),
                     "instruction": "Tell the user the page couldn't be read and why, in one "
                     "line. Do NOT invent its contents."},
                    {"type": "error", "tool": "scrape_website", "url": url[:120]})
        note = " (truncated to the first part)" if res.get("truncated") else ""
        return ({"success": True, "url": url, "title": res.get("title"),
                 "content": res.get("text"),
                 "instruction": f"This is the real page content{note}. Use it, and cite the "
                 "URL for any fact you take from it. Quote nothing that isn't here."},
                {"type": "website_scraped", "url": url[:160],
                 "title": res.get("title"), "agent": self.ROLE})

    def _tool_read_pdf(self, args: dict):
        url = (args.get("url") or "").strip()
        if not url:
            return {"error": "url required"}, {"type": "error", "tool": "read_pdf"}
        from app.services.content.web_content_service import read_pdf
        res = read_pdf(url)
        if not res.get("success"):
            return ({"success": False, "error": res.get("error"),
                     "instruction": "Tell the user the PDF couldn't be read and why, in one "
                     "line. Do NOT invent its contents."},
                    {"type": "error", "tool": "read_pdf", "url": url[:120]})
        note = f" (read {res.get('pages_read')} of {res.get('pages')} pages)" if res.get("truncated") else ""
        return ({"success": True, "url": url, "pages": res.get("pages"),
                 "content": res.get("text"),
                 "instruction": f"This is the real PDF text{note}, split into '[Page N]' markers. "
                 "For every fact/finding you take from it, name the page it came from (e.g. "
                 "'page 4: ...') alongside the document URL. Quote nothing that isn't here."},
                {"type": "pdf_read", "url": url[:160], "pages": res.get("pages"),
                 "agent": self.ROLE})

    # ── Tool handlers ─────────────────────────────────────────────────────────

    @staticmethod
    def _ctx(raw) -> dict:
        if isinstance(raw, dict):
            return dict(raw)
        if isinstance(raw, str) and raw.strip():
            return {"extra": raw.strip()}
        return {}

    def _tool_research_brief(self, args: dict):
        topic = (args.get("topic") or "").strip()
        if not topic:
            return {"error": "topic required"}, {"type": "error", "tool": "research_brief"}
        questions = args.get("questions") or []
        context = self._ctx(args.get("context"))
        if questions:
            context["questions"] = questions
        intent = topic if not questions else f"{topic} - investigate: " + "; ".join(questions[:5])
        # Search refused: companies the request names, and those on file, are read from their
        # own sites, as the dossier and the comparison do.
        from app.core.tavily_client import unavailable_reason
        if unavailable_reason(within_s=3600):
            try:
                company = self._agents.get_company(self.company_id) or {}
            except Exception:
                company = {}
            asked = " ".join([getattr(self, "_task", "") or "", topic, *map(str, questions)])
            about = " ".join(str(company.get(k) or "") for k in ("description", "knowledge"))[:3000]
            sites = sites_while_search_is_down(self.company_id, _NAME.findall(asked),
                                               str(company.get("name") or ""), about)
            if sites:
                context["option_sites"] = sites
        return self._run_and_publish("research_brief", intent, context)

    def _tool_competitor_dossier(self, args: dict):
        competitor = (args.get("competitor") or "").strip()
        if not competitor:
            return {"error": "competitor required"}, {"type": "error", "tool": "competitor_dossier"}
        context = self._ctx(args.get("context"))
        if args.get("focus"):
            context["focus"] = args["focus"]
        intent = f"Competitor dossier: {competitor}"
        context["competitor"] = competitor
        # The comparison's "us" column needs stored facts, not the writer's brand
        # instructions. _brand_profile_block says "we ARE [our category]", which
        # factual dossier chunks applied to the competitor being researched.
        from app.agents.marketing.research_identity import own_company_context, profile_text
        context.pop("our_company", None)
        try:
            company = self._agents.get_company(self.company_id)
            identity = own_company_context(company, [str(company.get("name") or "")]) if company else None
            if identity:
                context["our_company"] = profile_text(identity)
        except Exception as e:
            log.debug(f"workspace facts unavailable for dossier comparison: {e}")
        resolved = CompetitorDomainResolver(self.company_id, self._search).resolve(competitor)
        if resolved.domains:
            context["trusted_domains"] = resolved.domains
            context["domain_resolution"] = resolved.as_dict()
        return self._run_and_publish("competitor_dossier", intent, context)

    def _tool_verify_claim(self, args: dict):
        claim = (args.get("claim") or "").strip()
        if not claim:
            return {"error": "claim required"}, {"type": "error", "tool": "verify_claim"}
        context = self._ctx(args.get("context"))
        context["claim"] = claim
        return self._run_and_publish("claim_verdict", f"Verify claim: {claim}", context)

    def _tool_compare_matrix(self, args: dict):
        title = (args.get("title") or "").strip()
        options = [str(o).strip() for o in (args.get("options") or []) if str(o).strip()]
        # The companies the request names are always compared. Asked how we differ from two
        # named rivals, the model chose three unrelated writing tools instead.
        named = [n for n in dict.fromkeys(_NAME.findall(getattr(self, "_task", "") or ""))
                 if n.lower() not in _NOT_A_NAME
                 and not any(n.casefold() in o.casefold() for o in options)]
        if 0 < len(named) <= 4:
            options = (named + options)[:6]
        # A public name lookup can identify an unrelated business. The tenant's own
        # comparison row always comes from its stored profile, site knowledge and domain.
        from app.agents.marketing.research_identity import as_named, own_company_context, profile_text
        try:
            company = self._agents.get_company(self.company_id)
            if not company:
                raise ValueError("Workspace profile is unavailable")
        except Exception as exc:
            log.warning(f"Comparison identity unavailable: {exc}")
            return ({"error": "Workspace identity could not be read; retry the comparison. "
                              "Do not identify our company from a public name search."},
                    {"type": "error", "tool": "compare_matrix"})
        options = as_named(options, str(company.get("name") or ""))
        if not title or len(options) < 2:
            return (
                {"error": "title and at least 2 options required"},
                {"type": "error", "tool": "compare_matrix"},
            )
        context = self._ctx(args.get("context"))
        context["options"] = options
        if args.get("criteria"):
            context["criteria"] = args["criteria"]
        context.pop("own_company", None)
        identity = own_company_context(company, options)
        if identity:
            context["own_company"] = identity
            context["our_company"] = profile_text(identity)
        # Search refused: the companies being compared are read from their own sites. A
        # comparison with two named rivals came back with one row - ours.
        from app.core.tavily_client import unavailable_reason
        if unavailable_reason(within_s=3600):
            sites = sites_while_search_is_down(
                self.company_id, options[:5], str((identity or {}).get("name") or ""),
                context.get("our_company") or "")
            if sites:
                context["option_sites"] = sites
        intent = f"Compare: {title} - options: {', '.join(options)}"
        return self._run_and_publish("comparison_matrix", intent, context)

   
    def _llm_json(self, instruction: str, content: str):
        import json as _json, re as _re
        try:
            resp = llm(
                [{"role": "system", "content":
                    "Extract structured data. Output ONLY valid JSON, no prose. Use [] / \"\" for unknowns."},
                 {"role": "user", "content": f"{instruction}\n\nEVIDENCE:\n{content[:7000]}"}],
                None, GROQ_TEMPERATURE_CHAT, max_tokens=2000)
            raw = (resp.choices[0].message.content or "").strip()
            raw = _re.sub(r"^```(json)?|```$", "", raw, flags=_re.MULTILINE).strip()
            try:
                return _json.loads(raw)
            except Exception:
                s, e = raw.find("{"), raw.rfind("}")
                return _json.loads(raw[s:e + 1]) if s != -1 and e > s else None
        except Exception as e:
            log.warning(f"llm_json parse failed: {e}")
            return None

    def _tool_track_trend(self, args: dict):
        topic = (args.get("topic") or "").strip()
        if not topic:
            return {"error": "topic required"}, {"type": "error", "tool": "track_trend"}
        days = int(args.get("days") or 14)
        news = self._news_rows(days)
        past = self._memory_rows(f"{topic} trend research", 4)
        news_txt = "\n".join(f"- {n.get('title')}: {(n.get('summary') or '')[:160]}" for n in news[:12])
        past_txt = "\n".join(f"- {(m.get('content') or '')[:160]}" for m in past)
        if not news_txt and not past_txt:
            live = self._search_query(f"{topic} latest developments")
            news_txt = (live.get("results") or "")[:2500]
        data = self._llm_json(
            f"Topic: {topic}. From the news + past research, categorise what's happening into JSON. "
            "Each point's 'evidence' must be a short quote/paraphrase actually present in the news or "
            "past research below - never a generic restatement. Leave a bucket empty if nothing in "
            "the evidence fits it; do not invent an item to fill it.\n"
            '{"current_state":"", '
            '"new_launches":[{"point":"","evidence":""}], '
            '"funding":[{"point":"","evidence":""}], '
            '"acquisitions":[{"point":"","evidence":""}], '
            '"other_shifts":[{"point":"","evidence":""}], '
            '"implications":[{"point":"","evidence":""}], '
            '"confidence":"high|medium|low"}',
            f"NEWS:\n{news_txt}\n\nPAST RESEARCH:\n{past_txt}") or {}
        rows = []
        for label, key in (("New launch", "new_launches"), ("Funding", "funding"),
                           ("Acquisition", "acquisitions"), ("Other shift", "other_shifts"),
                           ("Implication", "implications")):
            for item in (data.get(key) or []):
                rows.append([label, item.get("point") or "", item.get("evidence") or ""])
        manifest = self._publish_research_table(
            f"Trend - {topic[:40]}", ["category", "point", "evidence"], rows)
        return ({"topic": topic, "trend": data, "news_items": len(news),
                 "artifacts": [manifest] if manifest else [],
                 "instruction": self._table_handback("trend report", manifest)},
                {"type": "trend_tracked", "topic": topic, "agent": self.ROLE})

    def _tool_find_leads(self, args: dict):
        icp = (args.get("icp") or "").strip()
        if not icp:
            return {"error": "icp required"}, {"type": "error", "tool": "find_leads"}
        count = min(int(args.get("count") or 10), 25)
        market = args.get("market") or ""
        evidence = self.web_research([
            f"companies matching {icp} {market}",
            f"list of {icp} {market}",
            f"top {icp} {market} 2026",
        ])
        leads = self._llm_json(
            f"Find up to {count} real companies matching this ICP: {icp} {market}. "
            'Return JSON {"leads":[{"company":"","website":"","why_fit":"","signal":""}]}. '
            "Only companies actually evidenced below - do NOT invent.", evidence)
        rows = []
        for l in ((leads or {}).get("leads") or [])[:count]:
            rows.append([l.get("company", ""), l.get("website", ""),
                         l.get("why_fit", ""), l.get("signal", "")])
        if not rows:
            return ({"success": False, "note": "No well-evidenced leads found - try a tighter ICP/market."},
                    {"type": "find_leads_done", "count": 0, "agent": self.ROLE})
        manifest = self._deliverables.write_table(
            self.company_id, agent_role=self.ROLE, department_id=self._dept_id,
            title=f"Leads - {icp[:40]}", headers=["company", "website", "why_fit", "signal"], rows=rows)
        self._artifacts.append(manifest)
        return ({"success": True, "leads_found": len(rows), "leads": rows[:count],
                 "artifacts": manifest["files"],
                 "instruction": "Summarise the leads and name the Excel/CSV file. Offer to push to CRM."},
                {"type": "find_leads_done", "count": len(rows), "agent": self.ROLE,
                 "files": [f["name"] for f in manifest["files"]]})

    def _tool_enrich_lead(self, args: dict):
        company = (args.get("company") or "").strip()
        if not company:
            return {"error": "company required"}, {"type": "error", "tool": "enrich_lead"}
        evidence = self.web_research([f"{company} company overview what they do",
                                      f"{company} industry headquarters employees"])
        prof = self._llm_json(
            f"Enrich the company '{company}'. Return JSON "
            '{"company":"","what_they_do":"","industry":"","size_signal":"","hq_markets":"","website":""}. '
            "Only evidenced facts.", evidence) or {}
        return ({"company": company, "profile": prof,
                 "instruction": "Present the firmographic profile; flag anything not evidenced."},
                {"type": "lead_enriched", "company": company, "agent": self.ROLE})

    def _tool_dedupe_data(self, args: dict):
        items = [str(x).strip() for x in (args.get("items") or []) if str(x).strip()]
        if not items:
            return {"error": "items required"}, {"type": "error", "tool": "dedupe_data"}
        from rapidfuzz import fuzz, utils
        kept, removed = [], []
        for it in items:
            if any(fuzz.token_sort_ratio(it, k, processor=utils.default_process) >= 90 for k in kept):
                removed.append(it)
            else:
                kept.append(it)
        return ({"input": len(items), "kept": kept, "removed": removed,
                 "removed_count": len(removed)},
                {"type": "data_deduped", "kept": len(kept), "removed": len(removed), "agent": self.ROLE})

    def _tool_export_table(self, args: dict):
        title = (args.get("title") or "Export").strip()
        headers = [str(h) for h in (args.get("headers") or [])]
        rows = [[str(c) for c in (r or [])] for r in (args.get("rows") or [])]
        if not headers or not rows:
            return {"error": "headers and rows required"}, {"type": "error", "tool": "export_table"}
        manifest = self._deliverables.write_table(
            self.company_id, agent_role=self.ROLE, department_id=self._dept_id,
            title=title, headers=headers, rows=rows)
        self._artifacts.append(manifest)
        sheets_connected = is_provider_connected(self._integrations, self.company_id, "google_sheets")
        note = ("Google Sheets is connected - this can be synced there (needs human approval)."
                if sheets_connected else
                "Exported as Excel + CSV. Connect Google Sheets to sync directly.")
        return ({"success": True, "rows": len(rows), "artifacts": manifest["files"],
                 "google_sheets_connected": sheets_connected, "note": note,
                 "instruction": "Tell the user the table is ready and name the Excel file."},
                {"type": "table_exported", "rows": len(rows), "agent": self.ROLE,
                 "files": [f["name"] for f in manifest["files"]]})

    def _tool_push_leads_to_crm(self, args: dict):
        leads = args.get("leads") or []
        if not leads:
            return {"error": "leads required"}, {"type": "error", "tool": "push_leads_to_crm"}
        provider = next((p for p in _CRM_PROVIDERS
                         if is_provider_connected(self._integrations, self.company_id, p)), None)
        if not provider:
            return ({"success": False, "status": "no_crm",
                     "message": "No CRM connected. Connect HubSpot/Salesforce/Zoho to push leads."},
                    {"type": "connect_tool_suggestion", "provider": "hubspot",
                     "reason": "to push gathered leads into your CRM", "agent": self.ROLE})
        from app.services.workflow.approval_service import ApprovalService
        approval = ApprovalService().request_approval(
            company_id=self.company_id,
            title=f"Push {len(leads)} leads to {provider.replace('_',' ').title()}",
            type="crm_push",
            payload={"provider": provider, "leads": leads[:50], "requested_by": self.node.get("name")},
            department_id=self._dept_id, risk_level="medium", created_by=self.node.get("name"))
        if not approval:
            return ({"success": False, "error": "could not create approval"},
                    {"type": "error", "tool": "push_leads_to_crm"})
        return ({"success": True, "status": "pending_approval", "provider": provider,
                 "approval_id": approval["id"], "count": len(leads),
                 "message": f"{len(leads)} leads queued to {provider} - pending human approval."},
                {"type": "approval_requested", "approval_id": approval["id"],
                 "title": approval.get("title"), "agent": self.ROLE})

    def _run_and_publish(
        self,
        report_type: str,
        intent: str,
        context: dict[str, Any],
    ) -> tuple[dict, dict]:
        try:
            result = self._engine.investigate(report_type, intent, context)
            if not result.evidence:
                # Nothing was read, so there is nothing to report: with the search plan used up, a
                # brief was published empty and handed back as "Research complete".
                from app.core.tavily_client import unavailable_reason
                raise RuntimeError(unavailable_reason(within_s=3600)
                                   or "the research found no evidence to report on")
            manifest = self._deliverables.publish(
                self.company_id,
                department_id=self._dept_id,
                agent_role=self.ROLE,
                report_type=report_type,
                title=result.plan.title,
                report=result.report,
                evidence_count=len(result.evidence),
            )
            self._artifacts.append(manifest)
            self._save_research_memory(report_type, result.plan.title, result.report)
            # Verbatim lines the schema already validated. The FULL structured dump used to
            # go to the model as well, told to "use it in your deliverable" - so the model
            # rewrote the whole dossier into chat, padding the real findings out with
            # training knowledge. That is where "Standard $99" and "15 billion links"
            # appeared while the published file said something else entirely. The report is
            # a file; the model's job here is to hand it over, not to retell it.
            points = manifest.get("summary_points") or []
            if not points:
                fallback = self._executive_summary(result.report, report_type)
                points = [fallback] if fallback else []
            primary = manifest.get("primary_html") or "report.md"
            tool_name = report_type if report_type != "claim_verdict" else "verify_claim"
            if report_type == "comparison_matrix":
                tool_name = "compare_matrix"
            return (
                {
                    "success": True,
                    "title": result.plan.title,
                    "report_type": report_type,
                    "headline_points": points,
                    "evidence_sources": len(result.evidence),
                    "domain_resolution": result.plan.context.get("domain_resolution"),
                    "artifacts": manifest["files"],
                    "primary_file": primary,
                    "report_id": manifest["report_id"],
                    "instruction": (
                        f"The report IS the deliverable and it is already written to "
                        f"'{primary}' - that is what the user opens. Your reply is a SHORT "
                        "hand-back: a line on what was produced, the headline_points above "
                        "verbatim if useful, and the file name. Do NOT reproduce the report "
                        "in chat, do NOT add sections, tables, pricing, dates or figures of "
                        "your own - any number not in headline_points above is one you would "
                        "be inventing, and the file already carries the real ones with their "
                        "sources."
                    ),
                },
                {
                    "type": f"{tool_name}_done",
                    "report_id": manifest["report_id"],
                    "title": result.plan.title,
                    "agent": self.ROLE,
                    "files": [f["name"] for f in manifest["files"]],
                },
            )
        except Exception as e:
            log.error(f"Research tool failed [{report_type}]: {e}")
            return (
                {
                    "error": str(e),
                    "report_type": report_type,
                    # Without this the model treats a failed tool as permission to answer
                    # from memory: a dossier came back with invented pricing, invented
                    # headcount and no files at all, which reads to the founder exactly
                    # like real research. A failure must look like a failure.
                    "instruction": (
                        "This research FAILED and produced no evidence and no files. Tell the "
                        "user plainly that it failed and offer to retry. Do NOT write the "
                        "report, the numbers, or any part of it from your own knowledge - "
                        "you have no sources here, so anything you write would be invented."
                    ),
                },
                {"type": "error", "tool": report_type, "agent": self.ROLE},
            )

    def _save_research_memory(self, report_type: str, title: str, report: Any) -> None:
        """Save a headline-level digest of this report to memory, separate from the
        generic 320-char per-turn save every agent already gets. A full competitor
        dossier now runs 10 sections deep - the generic truncation would keep almost
        none of it, so 'what changed since last time?' on a follow-up run would have
        nothing real to compare against. This keeps enough substance (up to ~1600
        chars) for that comparison to actually work."""
        parts: list[str] = []
        if hasattr(report, "competitor"):
            parts.append(f"Competitor: {report.competitor}")
        for label, attr in (
            ("Overview", "overview"), ("Positioning", "positioning"), ("Products", "products"),
            ("Pricing", "pricing_signals"), ("Audience", "audience"), ("Recent moves", "recent_moves"),
            ("Strengths", "strengths"), ("Weaknesses", "weaknesses"), ("Findings", "findings"),
        ):
            findings = getattr(report, attr, None)
            if findings:
                parts.append(label + ": " + "; ".join(f.headline for f in findings[:4]))
        if getattr(report, "channels", None):
            parts.append("Channels: " + ", ".join(report.channels))
        if getattr(report, "executive_summary", None):
            parts.append("Summary: " + "; ".join(report.executive_summary[:3]))
        if hasattr(report, "verdict"):
            parts.append(f"Claim: {report.claim} | Verdict: {report.verdict.value} | {report.summary}"[:400])
        if hasattr(report, "recommendation") and report.recommendation:
            parts.append(f"Recommendation: {report.recommendation}")
        digest = " | ".join(parts)[:1600]
        if not digest:
            return
        try:
            self._memory.save(
                company_id=self.company_id,
                memory_type="research_finding",
                title=f"{report_type}: {title}"[:120],
                content=digest,
                source=f"agent:{self.ROLE}",
                department_id=self._dept_id,
                agent_id=self._agent_id,
            )
        except Exception as e:
            log.warning(f"research memory digest save failed: {e}")

    # ── Output ────────────────────────────────────────────────────────────────

    #: Tools whose result is a sourced report file - what a research job delivers.
    _REPORT_TOOLS = frozenset({
        "research_brief", "competitor_dossier", "verify_claim", "compare_matrix", "track_trend",
        "swot_analysis", "feature_research", "pricing_research", "market_sizing",
        "user_feedback_themes", "research_report"})
    #: The job's own line for what to produce, in a delegated task.
    _WHAT = re.compile(r"(?mi)^\s*What:\s*(.+)$")

    # ── One report per job ────────────────────────────────────────────────────

    def _make_plan(self, task: str, tools: list) -> list[str]:
        return self._one_report(task, super()._make_plan(task, tools), tools)

    def _one_report(self, task: str, plan: list[str], tools: list) -> list[str]:
        """The plan, with the one report the job delivers in place of every report it listed.

        Asked twice for the same competitor brief, the planner listed research_brief once and
        compare_matrix with research_brief the next time, and the run delivered whichever it called
        first: a sourced brief, then a table of five brands each marked "not found". Which report a
        job gets is decided here, once, from the deliverable the job names."""
        planned = [p for p in plan if p in self._REPORT_TOOLS]
        offered = {t["function"]["name"]: t["function"].get("description") or "" for t in tools
                   if t["function"]["name"] in self._REPORT_TOOLS}
        if not planned or len(offered) < 2:
            return plan
        # Undecided, the general brief: it answers any research question, a narrower report only its own.
        chosen = (self._choose_report(task, offered)
                  or ("research_brief" if "research_brief" in planned else planned[0]))
        if chosen not in planned or len(planned) > 1:
            log.info(f"research job delivers {chosen} (planned {planned})")
        return [p for p in plan if p not in self._REPORT_TOOLS] + [chosen]

    def _choose_report(self, task: str, offered: dict[str, str]) -> str:
        """The report tool whose output is the deliverable the job names, "" when it cannot be told."""
        import json as _json
        listing = "\n".join(f"- {name}: {about}" for name, about in offered.items())
        try:
            resp = llm(
                [{"role": "system", "content":
                    "A research job hands the founder ONE report. Choose the tool whose report is the "
                    "deliverable this job names."},
                 {"role": "user", "content":
                    f"JOB:\n{self._job_text(task)[:800]}\n\nREPORT TOOLS:\n{listing}\n\n"
                    "Choose by the FORM of what the founder will be handed, never by the topic:\n"
                    "- A brief, an overview, a summary or a list - about a market, a question or "
                    "several companies - is the research brief, however many companies it covers.\n"
                    "- A side-by-side comparison table only when the job asks for named options to be "
                    "compared with each other.\n"
                    "- One named company in depth is that company's dossier.\n"
                    "- A claim to check is a verdict on that claim.\n"
                    "- A narrower report (pricing, market size, SWOT, features, user feedback, a trend, "
                    "the periodic roll-up) only when the job asks for exactly that.\n"
                    "- When the job names no form, the research brief.\n"
                    'Reply with JSON only: {"report": "tool_name"}'}],
                None, 0.0, 300, reasoning_effort="low",
            )
            m = re.search(r"\{.*\}", resp.choices[0].message.content or "", re.S)
            name = str(_json.loads(m.group(0)).get("report") or "").strip() if m else ""
        except Exception as e:
            log.warning(f"report choice failed (keeping the plan's): {type(e).__name__}: {e}")
            return ""
        return name if name in offered else ""

    def _scope_tools(self, all_tools: list, task: str) -> list:
        """Once the job's report is settled, the other reports are not offered. Left in view, the
        report the plan did not choose was still called first on some runs."""
        scoped = super()._scope_tools(all_tools, task)
        report = {p for p in (getattr(self, "_plan", None) or []) if p in self._REPORT_TOOLS}
        if not report:
            return scoped
        return [t for t in scoped
                if t["function"]["name"] in report or t["function"]["name"] not in self._REPORT_TOOLS]

    def _report_the_job(self) -> str:
        """The hand-back for a research job that was about to end without its report: the brief is
        researched now, on the job itself. "" when it cannot be.

        Planned as research_brief and compare_matrix, two delegated jobs ran only web searches. Told
        once to run the plan, the model ran another search and answered "No further tool calls are
        necessary": one founder got no brief at all, the other a list of twenty written from memory,
        its quotes credited to vendors' sites, marked "high confidence"."""
        import json as _json
        task = getattr(self, "_task", "") or ""
        what = self._WHAT.search(task)
        topic = (what.group(1) if what else task).strip()[:300]
        if not topic:
            return ""
        context: dict = {"extra": task[:1500]}
        # Whose competitors, whose market: without it, "the top 20 competitor SaaS platforms" was
        # researched as SaaS at large and came back as CRM funding rounds.
        try:
            from app.agents.marketing.research_identity import own_company_context, profile_text
            company = self._agents.get_company(self.company_id) or {}
            identity = own_company_context(company, [str(company.get("name") or "")]) if company else None
            if identity:
                context["our_company"] = profile_text(identity)
        except Exception as e:
            log.debug(f"workspace facts unavailable for the job's brief: {e}")
        log.info(f"research job ending without a report - researching it now: {topic[:120]}")
        try:
            result, _action = self._tool_research_brief({"topic": topic, "context": context})
        except Exception as e:
            log.warning(f"research brief for the job failed: {type(e).__name__}: {e}")
            result = {}
        if not result.get("success"):
            # Said plainly, in place of a line claiming the work was done.
            from app.core.tavily_client import unavailable_reason
            reason = unavailable_reason(within_s=3600)
            return ("There is no report yet. " + (reason or "The research ran into an error; ask me "
                                                   "to run it again."))
        # Read this run, like any tool result: the names in it are found, not filled in, and the
        # check for invented people must not strike the companies the report researched.
        messages = getattr(self, "_run_messages", None)
        if isinstance(messages, list):
            messages.append({"role": "user", "content": "RESULT OF research_brief:\n"
                             + _json.dumps(result, ensure_ascii=False, default=str)[:12000]})
        points = [str(p) for p in (result.get("headline_points") or []) if str(p).strip()][:5]
        return (f"**{result['title']}** - the sourced report is in {result['primary_file']}."
                + ("\n\n" + "\n".join(f"- {p}" for p in points) if points else ""))

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        planned = {t for t in (getattr(self, "_plan", None) or []) if t in self._REPORT_TOOLS}
        if planned and not self._artifacts and not getattr(self, "_run_failed", False):
            output = self._report_the_job() or output
        base = super()._result(output, actions, delegations)
        if not self._artifacts:
            # A report tool's sources are the pages it read; a reply written by hand cites
            # only what this run opened.
            unread = unread_sources(base.get("output") or "", self._read_this_run())
            if unread:
                log.warning(f"research: withdrew a reply citing pages never opened {unread[:4]}")
                base["output"] = (
                    "No brief this time. What I wrote cites pages that were never opened in this "
                    "run (" + ", ".join(unread[:4]) + "), so its facts cannot be checked against "
                    "them. It needs another run that reads those pages first.")
                base["unread_sources"], base["withdrawn"] = unread, True
        if self._artifacts:
            base["artifacts"] = self._artifacts
            file_names = []
            for a in self._artifacts:
                file_names.extend(f["name"] for f in a.get("files", []))
            # Only append the list when the reply names none of the files itself. This used
            # to test for "report.md" alone, which is no longer the primary artifact - a
            # reply that correctly named the HTML report still got the whole list stapled on.
            if file_names and not any(n in output for n in file_names):
                base["output"] = (
                    output.rstrip()
                    + "\n\n---\n**Generated files:** "
                    + ", ".join(sorted(set(file_names)))
                )
        return base

    # ── Engine adapters ───────────────────────────────────────────────────────

    def _search_query(self, query: str, opts: dict | None = None) -> dict:
        opts = opts or {}
        try:
            kwargs: dict = {"max_results": 4}
            if "include_domains" in opts:
                kwargs["include_domains"] = opts["include_domains"]
            if opts.get("factual"):
                kwargs["factual"] = True
            out = self._search.search(self.company_id, query, **kwargs)
            return out
        except Exception as e:
            log.warning(f"scoped search failed: {e}")
            out, _ = self._web_search({"query": query})
            return out if isinstance(out, dict) else {"results": "", "query_used": query}

    def _news_rows(self, days: int) -> list[dict]:
        out, _ = self._get_news({"days": days})
        return (out.get("news") or []) if isinstance(out, dict) else []

    def _memory_rows(self, query: str, limit: int) -> list[dict]:
        try:
            return self._memory.search(self.company_id, query, limit=limit) or []
        except Exception:
            return []

    def _executive_summary(self, report: Any, report_type: str) -> str:
        if hasattr(report, "executive_summary") and report.executive_summary:
            return "; ".join(report.executive_summary[:5])
        if report_type == "claim_verdict":
            return f"{report.verdict.value}: {report.summary[:200]}"
        if isinstance(report, ComparisonMatrixReport):
            return report.recommendation[:300] if report.recommendation else (
                f"Compared {len(report.rows)} options on {len(report.criteria)} criteria."
            )
        if isinstance(report, CompetitorDossierReport):
            parts = [f.headline for f in (report.positioning or [])[:2]]
            parts += [f.headline for f in (report.strengths or [])[:2]]
            if parts:
                return "; ".join(parts)
        if hasattr(report, "findings") and report.findings:
            return "; ".join(f.headline for f in report.findings[:4])
        return "Research complete - see structured output."

    def _tool_find_contacts_at_company(self, args: dict):
        """Company → named people with addresses → the leads pipeline.

        This is the step that was missing between research and outreach: a list of
        target companies is real work, but nobody can email a company. Without a
        connected finder the honest answer is that it cannot be done - a guessed
        address bounces, and bounces are what get a sending domain blocked.
        """
        company_name = (args.get("company_name") or "").strip()
        if not company_name:
            return ({"error": "company_name required"},
                    {"type": "error", "tool": "find_contacts_at_company"})

        import asyncio
        from app.services.outreach.prospect_enrichment_service import ProspectEnrichmentService
        svc = ProspectEnrichmentService()

        limit = min(int(args.get("limit") or 3), 10)
        try:
            found = asyncio.run(svc.find_contacts(
                self.company_id,
                company_name=company_name,
                domain=(args.get("domain") or "").strip(),
                titles=[t for t in (args.get("titles") or []) if t],
                limit=limit,
            ))
        except Exception as e:
            return ({"error": f"lookup failed: {str(e)[:120]}"},
                    {"type": "error", "tool": "find_contacts_at_company"})

        if not found.get("success"):
            return (
                {"success": False, "reason": found.get("reason"),
                 "message": found.get("message"),
                 "instruction": "Say plainly that contacts cannot be found without a connected "
                                "provider, and name Apollo or Hunter. Do NOT guess email "
                                "addresses from a name and domain - guessed addresses bounce, "
                                "and bounces damage the company's ability to send at all."},
                {"type": "connect_tool_suggestion", "provider": "apollo",
                 "reason": "to turn target companies into contactable people",
                 "agent": self.ROLE},
            )

        contacts = found.get("contacts") or []
        if not contacts:
            return ({"success": True, "contacts": [], "company": company_name,
                     "provider": found.get("provider"), "message": found.get("message"),
                     "instruction": "Report that nobody was found for this company, and that "
                                    "this means the provider has no one listed - not that the "
                                    "company has no staff."},
                    {"type": "contacts_searched", "company": company_name, "count": 0,
                     "agent": self.ROLE})

        # Verify what we can before anyone emails it. An unverified address is kept but
        # labelled, so the person deciding to send knows what they are sending into.
        for c in contacts:
            if c.get("email"):
                try:
                    c["verification"] = asyncio.run(svc.verify_email(self.company_id, c["email"]))
                except Exception:
                    c["verification"] = {"verified": False, "checked": False}

        saved = 0
        if args.get("save_to_pipeline", True):
            saved = svc.save_as_leads(self.company_id, contacts, company_name=company_name)

        rows = [[c.get("name", ""), c.get("title", ""), c.get("email", ""),
                 (c.get("verification") or {}).get("status", "not checked")]
                for c in contacts]
        self._publish_table(f"Contacts - {company_name[:40]}",
                            ["name", "title", "email", "verified"], rows)

        with_email = sum(1 for c in contacts if c.get("email"))
        return (
            {"success": True, "company": company_name, "provider": found.get("provider"),
             "contacts": contacts, "with_email": with_email, "saved_as_leads": saved,
             "instruction": "List who was found and which addresses are verified. Say clearly "
                            "how many have no address yet - those cannot be emailed. "
                            + (f"{saved} are now in the leads pipeline for sales to work."
                               if saved else "")},
            {"type": "contacts_found", "company": company_name, "count": len(contacts),
             "saved": saved, "agent": self.ROLE},
        )

    # ── Periodic research report (aggregates real recent research) ──────────────

    def _tool_research_report(self, args: dict):
        """Roll up what the research function actually PRODUCED lately - it does not re-run
        research, it reports on it. Grounded in the deliverables shelf and saved research, so
        the digest reflects real work; an empty period is reported as empty, not padded."""
        from datetime import datetime, timezone, timedelta
        days = int(args.get("period_days") or 7)
        since = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()

        # What Morgan produced recently, from the shelf.
        produced = []
        try:
            for d in self._deliverables.list_recent(self.company_id, limit=40):
                if (d.get("created") or "") >= since:
                    produced.append({"title": d.get("title"), "type": d.get("report_type"),
                                     "date": d.get("created")})
        except Exception as e:
            log.debug(f"research report shelf read failed: {e}")

        # Recent research saved to memory (findings, competitor notes, trends).
        mem = []
        try:
            for m in self._memory_rows("research competitor trend finding market", 12):
                c = (m.get("content") or "").strip()
                if c:
                    mem.append(c[:220])
        except Exception:
            pass

        if not produced and not mem:
            return ({"success": True, "no_research": True, "period_days": days,
                     "instruction": "No research was produced in this window, so there is nothing to "
                                    "roll up. Say so plainly - don't invent competitors, trends or "
                                    "findings to fill a report. Suggest what to research next if useful."},
                    {"type": "research_report", "items": 0, "agent": self.ROLE})

        import json as _json
        data = self._llm_json(
            f"Roll up the research produced in the last {days} days into a founder-facing digest. "
            "Use ONLY what is in the produced deliverables and saved research below - do not add "
            "competitors, trends or findings that aren't there, and give real counts.\n"
            '{"new_competitors":[], "new_trends":[], "key_findings":[], "opportunities":[], '
            '"recommendations":[{"recommendation":"","why":""}], "summary":""}',
            f"PRODUCED THIS PERIOD:\n{_json.dumps(produced)}\n\nSAVED RESEARCH:\n" + "\n".join(f"- {x}" for x in mem)
        ) or {}

        counts = {"new competitors": len(data.get("new_competitors") or []),
                  "new trends": len(data.get("new_trends") or []),
                  "key findings": len(data.get("key_findings") or []),
                  "opportunities": len(data.get("opportunities") or []),
                  "recommendations": len(data.get("recommendations") or [])}
        rows = [[k, v] for k, v in counts.items()]
        for r in (data.get("recommendations") or [])[:8]:
            rows.append(["RECOMMENDATION", f"{r.get('recommendation')} - {r.get('why')}"])
        self._publish_research_table(f"Research report - last {days} days", ["item", "value"], rows)
        return ({"success": True, "period_days": days, "counts": counts,
                 "new_competitors": data.get("new_competitors"), "new_trends": data.get("new_trends"),
                 "opportunities": data.get("opportunities"), "recommendations": data.get("recommendations"),
                 "summary": data.get("summary"), "deliverables_this_period": len(produced),
                 "instruction": "Present the digest: the counts (new competitors, trends, findings, "
                                "opportunities), then the recommendations - which is the point, not "
                                "just tallies. Everything is drawn from research actually produced "
                                "this period; claim nothing beyond it."},
                {"type": "research_report", "items": len(produced), "agent": self.ROLE})

    # ── Structured research: SWOT, feature, pricing, feedback, market size ───────

    def _publish_research_table(self, title: str, headers: list, rows: list):
        if not rows:
            return None
        manifest = self._deliverables.write_table(
            self.company_id, agent_role=self.ROLE, department_id=self._dept_id,
            title=title, headers=headers, rows=rows)
        self._artifacts.append(manifest)
        return manifest

    @staticmethod
    def _table_handback(what: str, manifest: dict | None) -> str:
        """Point at HTML + Excel — do not retype the table into chat."""
        if not manifest:
            return f"Present the {what} from the research."
        primary = manifest.get("primary_html")
        names = [str(f.get("name") or "") for f in (manifest.get("files") or [])
                 if isinstance(f, dict) and f.get("name")]
        xlsx = next((n for n in names if n.endswith((".xlsx", ".csv"))), None)
        bits = []
        if primary:
            bits.append(f"HTML report '{primary}'")
        if xlsx:
            bits.append(f"spreadsheet '{xlsx}'")
        files = " and ".join(bits) if bits else "the published files"
        points = manifest.get("summary_points") or []
        tip = ""
        if points:
            tip = " Headline rows (verbatim): " + "; ".join(str(p)[:120] for p in points[:3]) + "."
        return (
            f"The {what} IS the deliverable in {files}.{tip} Your reply is a short hand-back "
            "naming those files and 2-3 headline points — do NOT retype the full table into chat."
        )

    def _tool_swot_analysis(self, args: dict):
        subject = (args.get("subject") or "").strip()
        if not subject:
            return {"error": "subject required"}, {"type": "error", "tool": "swot_analysis"}
        market = args.get("market") or ""
        competitors = args.get("competitors") or []
        evidence = self.web_research([
            f"{subject} strengths advantages {market}",
            f"{subject} weaknesses criticism limitations",
            f"{market} market opportunities trends 2026",
            *([f"{c} vs {subject}" for c in competitors[:2]]),
        ])
        data = self._llm_json(
            f"Build a SWOT for '{subject}'{(' in ' + market) if market else ''}. Ground EVERY point "
            "in the evidence - if the evidence doesn't support a quadrant, leave it short rather "
            "than padding with generic items. Each point one concrete line.\n"
            '{"strengths":[], "weaknesses":[], "opportunities":[], "threats":[], "assessment":""}',
            evidence) or {}
        if not any(data.get(k) for k in ("strengths", "weaknesses", "opportunities", "threats")):
            return ({"error": "The research was too thin to build a grounded SWOT - try a more "
                     "specific subject/market."}, {"type": "error", "tool": "swot_analysis"})
        rows = []
        for quad in ("strengths", "weaknesses", "opportunities", "threats"):
            for item in (data.get(quad) or []):
                rows.append([quad.title(), item])
        manifest = self._publish_research_table(f"SWOT - {subject[:40]}", ["quadrant", "point"], rows)
        return ({"success": True, "subject": subject, "swot": data, "assessment": data.get("assessment"),
                 "artifacts": [manifest] if manifest else [],
                 "instruction": self._table_handback("SWOT", manifest)},
                {"type": "swot_analysis", "subject": subject, "agent": self.ROLE})

    def _tool_feature_research(self, args: dict):
        feature = (args.get("feature") or "").strip()
        if not feature:
            return {"error": "feature required"}, {"type": "error", "tool": "feature_research"}
        competitors = args.get("competitors") or []
        evidence = self.web_research([
            f"{feature} feature how it works best products",
            f"{feature} comparison tools 2026",
            *([f"{c} {feature}" for c in competitors[:3]]),
        ])
        data = self._llm_json(
            f"Research the feature '{feature}' across real products. From the evidence: who has it, "
            "what their version includes, the table-stakes everyone has, the differentiators only "
            "some have, and gaps to exploit. Only products in the evidence - invent nothing.\n"
            '{"who_has_it":[{"product":"","their_version":""}], "table_stakes":[], '
            '"differentiators":[], "gaps_to_exploit":[], "recommendation":""}',
            evidence) or {}
        who = data.get("who_has_it") or []
        if not who and not data.get("table_stakes"):
            return ({"error": "Research didn't surface concrete products with this feature - refine "
                     "the feature name or name competitors."}, {"type": "error", "tool": "feature_research"})
        rows = [[w.get("product"), w.get("their_version")] for w in who]
        manifest = self._publish_research_table(
            f"Feature research - {feature[:40]}", ["product", "their version"], rows)
        return ({"success": True, "feature": feature, "research": data,
                 "recommendation": data.get("recommendation"),
                 "artifacts": [manifest] if manifest else [],
                 "instruction": self._table_handback("feature research", manifest)},
                {"type": "feature_research", "feature": feature, "agent": self.ROLE})

    def _tool_pricing_research(self, args: dict):
        competitors = [c for c in (args.get("competitors") or []) if str(c).strip()][:6]
        if not competitors:
            return {"error": "competitors required"}, {"type": "error", "tool": "pricing_research"}
        ptype = args.get("product_type") or ""
        evidence = self.web_research([f"{c} pricing plans cost per month {ptype}" for c in competitors])
        data = self._llm_json(
            f"Compare pricing for: {', '.join(competitors)}. Use ONLY figures found in the evidence. "
            "For any field not publicly stated, put 'not disclosed' - NEVER guess a price.\n"
            '{"rows":[{"competitor":"","entry_price":"","free_trial":"","enterprise":"",'
            '"api_pricing":"","source":""}], "note":""}',
            evidence) or {}
        prows = data.get("rows") or []
        if not prows:
            return ({"error": "Couldn't find public pricing - many tools hide it behind 'contact "
                     "sales'."}, {"type": "error", "tool": "pricing_research"})
        rows = [[r.get("competitor"), r.get("entry_price") or "not disclosed",
                 r.get("free_trial") or "?", r.get("enterprise") or "not disclosed",
                 r.get("api_pricing") or "-"] for r in prows]
        manifest = self._publish_research_table(
            "Pricing comparison",
            ["competitor", "entry price", "free trial", "enterprise", "API"], rows)
        return ({"success": True, "competitors": competitors, "pricing": prows, "note": data.get("note"),
                 "artifacts": [manifest] if manifest else [],
                 "instruction": self._table_handback("pricing comparison", manifest)},
                {"type": "pricing_research", "count": len(prows), "agent": self.ROLE})

    def _tool_user_feedback_themes(self, args: dict):
        topic = (args.get("topic") or "").strip()
        if not topic:
            return {"error": "topic required"}, {"type": "error", "tool": "user_feedback_themes"}
        sources = args.get("sources") or ["reddit", "g2", "capterra"]
        evidence = self.web_research([
            f"{topic} reddit user complaints problems",
            f"{topic} G2 Capterra reviews pros cons",
            f"{topic} most requested features users want",
        ])
        data = self._llm_json(
            f"From real user discussion of '{topic}' (sources: {', '.join(sources)}), aggregate into "
            "themes. Only what the evidence shows - drop unsupported themes. Rough frequency where "
            "visible. 'evidence' must be a short quote or close paraphrase actually present in the "
            "discussion above (not a generic restatement of the theme) - this is what backs the claim.\n"
            '{"pain_points":[{"theme":"","frequency":"","evidence":""}], "most_requested":'
            '[{"feature":"","frequency":"","evidence":""}], "complaints":[], "note":""}',
            evidence) or {}
        pains = data.get("pain_points") or []
        reqs = data.get("most_requested") or []
        if not pains and not reqs:
            return ({"success": True, "topic": topic, "no_signal": True,
                     "instruction": "The research didn't surface concrete user feedback themes. Say so "
                                    "plainly - don't invent pain points or feature requests."},
                    {"type": "user_feedback_themes", "count": 0, "agent": self.ROLE})
        rows = [["pain point", p.get("theme"), p.get("frequency") or "", p.get("evidence") or ""] for p in pains]
        rows += [["requested", r.get("feature"), r.get("frequency") or "", r.get("evidence") or ""] for r in reqs]
        manifest = self._publish_research_table(
            f"User feedback - {topic[:40]}",
            ["type", "theme", "frequency", "evidence"], rows)
        return ({"success": True, "topic": topic, "pain_points": pains, "most_requested": reqs,
                 "artifacts": [manifest] if manifest else [],
                 "instruction": self._table_handback("user feedback themes", manifest)},
                {"type": "user_feedback_themes", "count": len(pains) + len(reqs), "agent": self.ROLE})

    def _tool_market_sizing(self, args: dict):
        market = (args.get("market") or "").strip()
        if not market:
            return {"error": "market required"}, {"type": "error", "tool": "market_sizing"}
        geo = args.get("geography") or ""
        evidence = self.web_research([
            f"{market} market size TAM {geo} 2026",
            f"{market} market CAGR growth rate forecast",
            f"{market} industry report billion revenue {geo}",
        ])
        data = self._llm_json(
            f"Find the market size for '{market}'{(' in ' + geo) if geo else ''}. Report ONLY figures "
            "in the evidence, each with its SOURCE. If no credible published figure exists for a "
            "field, put 'no credible figure found' - NEVER invent or round a number into existence.\n"
            '{"tam":{"value":"","source":""}, "sam":{"value":"","source":""}, '
            '"som":{"value":"","source":""}, "cagr":{"value":"","source":""}, '
            '"caveat":"", "top_geographies":[]}',
            evidence) or {}

        def _cell(d):
            return f"{(d or {}).get('value') or 'no credible figure found'}"
        rows = [["TAM", _cell(data.get("tam")), (data.get("tam") or {}).get("source") or "-"],
                ["SAM", _cell(data.get("sam")), (data.get("sam") or {}).get("source") or "-"],
                ["SOM", _cell(data.get("som")), (data.get("som") or {}).get("source") or "-"],
                ["CAGR", _cell(data.get("cagr")), (data.get("cagr") or {}).get("source") or "-"]]
        manifest = self._publish_research_table(
            f"Market sizing - {market[:40]}", ["metric", "figure", "source"], rows)
        return ({"success": True, "market": market, "sizing": data, "caveat": data.get("caveat"),
                 "artifacts": [manifest] if manifest else [],
                 "instruction": self._table_handback("market sizing", manifest)
                 + " Lead with the caveat that market sizes are third-party estimates."},
                {"type": "market_sizing", "market": market, "agent": self.ROLE})
