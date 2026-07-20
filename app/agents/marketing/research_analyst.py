"""
Research Analyst (Morgan) — evidence executor with structured reports and file deliverables.

Uses ResearchEngine for dynamic planning/gathering/synthesis (no static query maps).
Every major tool publishes markdown + JSON + CSV artifacts, not chat-only output.
"""

from __future__ import annotations

from typing import Any

from app.agents.base import EmployeeAgent, tool, llm, GROQ_TEMPERATURE_CHAT
from app.agents.marketing.research_engine import ResearchEngine
from app.agents.marketing.schemas import ComparisonMatrixReport
from app.services.research_deliverable_service import ResearchDeliverableService
from app.services.competitor_domain_resolver import CompetitorDomainResolver
from app.repositories.integration_repository import IntegrationRepository
from app.utils.provider_utils import is_provider_connected
from app.core.logger import get_logger

log = get_logger(__name__)

# CRM providers the analyst can push leads to once connected via Pipedream.
_CRM_PROVIDERS = ("hubspot", "salesforce", "zoho_crm")


class ResearchAnalyst(EmployeeAgent):
    ROLE = "research_analyst"

    def __init__(self, company_id: str, node: dict, *, depth: int = 0):
        super().__init__(company_id, node, depth=depth)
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
            "2) Use your research tools — they produce structured reports AND files (markdown, JSON, CSV).\n"
            "3) save_learning for durable facts the marketing team must remember.\n"
            "4) Final reply must summarise findings AND list generated files (report.md, data.json, CSVs).\n"
            "RULES:\n"
            "- Never invent exact revenue, market share, or statistics — only evidence-backed claims.\n"
            "- Tag confidence honestly; list gaps when sources are thin.\n"
            "- You do NOT set strategy, launch campaigns, or write final ad copy — you deliver evidence."
        )

    # ── Tools ─────────────────────────────────────────────────────────────────

    def _extra_tools(self) -> list:
        return [
            tool(
                "research_brief",
                "Produce a multi-angle research brief with executive summary, cited findings, "
                "confidence levels, gaps, and recommended actions. Publishes report.md + data.json + findings.csv.",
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
                "Side-by-side comparison of 2-6 options (competitors, channels, vendors). "
                "Publishes report.md + comparison.csv + comparison.xlsx (Excel) + data.json.",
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
                "Turn a target company into people you can actually email — names, roles and "
                "verified addresses — and put them into the leads pipeline. Needs Apollo or "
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
                "Read the full main content of a specific web page by URL — the actual article "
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
                "Extract the text of a PDF from its URL — reports, whitepapers, filings, research "
                "papers, spec sheets. Returns the text (with page markers) to analyse, quote and "
                "cite. Scanned/image-only PDFs have no extractable text (that would need OCR).",
                {"url": {"type": "string", "description": "Full http(s) URL of the PDF"}},
                ["url"],
            ),
            tool(
                "analyze_spreadsheet",
                "Run an EXACT computation on an uploaded spreadsheet (CSV/Excel) using its "
                "file_id from the data profile in the conversation. Use this for any number the "
                "profile doesn't already give — a per-group total, a filtered count, a ranking, "
                "a correlation — instead of estimating from the sample rows. Column names must "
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
                "Get the full transcript of a YouTube video from its URL — a talk, product "
                "demo, competitor webinar, interview, tutorial. Returns the spoken text to "
                "summarise, quote and cite. Videos with captions disabled have no transcript.",
                {"url": {"type": "string", "description": "YouTube video URL or 11-char id"}},
                ["url"],
            ),
            tool(
                "reddit_search",
                "Search Reddit for what real users are saying — pain points, product "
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
                "Read one Reddit thread in full — the post plus its top comments — from its "
                "URL. Use after reddit_search to go deep on a discussion that matters.",
                {"url": {"type": "string", "description": "Reddit thread URL (…/comments/…)"},
                 "top_comments": {"type": "integer"}},
                ["url"],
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
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

    def _tool_youtube_transcript(self, args: dict):
        url = (args.get("url") or "").strip()
        if not url:
            return {"error": "url required"}, {"type": "error", "tool": "youtube_transcript"}
        from app.services.social_research_service import youtube_transcript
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
        from app.services.social_research_service import reddit_search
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
        return ({"success": True, "query": query, "posts": res.get("posts"),
                 "note": res.get("note"),
                 "instruction": "Summarise the sentiment/themes across these real posts and "
                 "cite links. Use reddit_thread to go deeper on any one."},
                {"type": "reddit_searched", "query": query[:100], "agent": self.ROLE})

    def _tool_reddit_thread(self, args: dict):
        url = (args.get("url") or "").strip()
        if not url:
            return {"error": "url required"}, {"type": "error", "tool": "reddit_thread"}
        from app.services.social_research_service import reddit_thread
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
        from app.services.spreadsheet_service import analyze
        res = analyze(file_id, operation, params)
        if not res.get("success"):
            return ({"success": False, "error": res.get("error"),
                     "instruction": "Tell the user what went wrong in one line; do not "
                     "invent a number."},
                    {"type": "error", "tool": "analyze_spreadsheet"})
        return ({"success": True, "result": res,
                 "instruction": "This is an exact pandas result — state it directly and, "
                 "where useful, say what it means."},
                {"type": "spreadsheet_analyzed", "operation": operation, "agent": self.ROLE})

    def _tool_scrape_website(self, args: dict):
        url = (args.get("url") or "").strip()
        if not url:
            return {"error": "url required"}, {"type": "error", "tool": "scrape_website"}
        from app.services.web_content_service import scrape_url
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
        from app.services.web_content_service import read_pdf
        res = read_pdf(url)
        if not res.get("success"):
            return ({"success": False, "error": res.get("error"),
                     "instruction": "Tell the user the PDF couldn't be read and why, in one "
                     "line. Do NOT invent its contents."},
                    {"type": "error", "tool": "read_pdf", "url": url[:120]})
        note = f" (read {res.get('pages_read')} of {res.get('pages')} pages)" if res.get("truncated") else ""
        return ({"success": True, "url": url, "pages": res.get("pages"),
                 "content": res.get("text"),
                 "instruction": f"This is the real PDF text{note}. Use it, and cite the "
                 "document for any fact you take from it. Quote nothing that isn't here."},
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
        intent = topic if not questions else f"{topic} — investigate: " + "; ".join(questions[:5])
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
        if not title or len(options) < 2:
            return (
                {"error": "title and at least 2 options required"},
                {"type": "error", "tool": "compare_matrix"},
            )
        context = self._ctx(args.get("context"))
        context["options"] = options
        if args.get("criteria"):
            context["criteria"] = args["criteria"]
        intent = f"Compare: {title} — options: {', '.join(options)}"
        return self._run_and_publish("comparison_matrix", intent, context)

    # ── New analyst tools ──────────────────────────────────────────────────────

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
            f"Topic: {topic}. From the news + past research, return JSON: "
            '{"current_state":"", "whats_new":[], "shifts":[], "so_what_for_us":[], "confidence":"high|medium|low"}',
            f"NEWS:\n{news_txt}\n\nPAST RESEARCH:\n{past_txt}") or {}
        return ({"topic": topic, "trend": data, "news_items": len(news),
                 "instruction": "Summarise the trend, what changed, and the implication for us. Cite news where used."},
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
            "Only companies actually evidenced below — do NOT invent.", evidence)
        rows = []
        for l in ((leads or {}).get("leads") or [])[:count]:
            rows.append([l.get("company", ""), l.get("website", ""),
                         l.get("why_fit", ""), l.get("signal", "")])
        if not rows:
            return ({"success": False, "note": "No well-evidenced leads found — try a tighter ICP/market."},
                    {"type": "find_leads_done", "count": 0, "agent": self.ROLE})
        manifest = self._deliverables.write_table(
            self.company_id, agent_role=self.ROLE, department_id=self._dept_id,
            title=f"Leads — {icp[:40]}", headers=["company", "website", "why_fit", "signal"], rows=rows)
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
        note = ("Google Sheets is connected — this can be synced there (needs human approval)."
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
        from app.services.approval_service import ApprovalService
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
                 "message": f"{len(leads)} leads queued to {provider} — pending human approval."},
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
            summary = self._executive_summary(result.report, report_type)
            tool_name = report_type if report_type != "claim_verdict" else "verify_claim"
            if report_type == "comparison_matrix":
                tool_name = "compare_matrix"
            return (
                {
                    "success": True,
                    "title": result.plan.title,
                    "report_type": report_type,
                    "summary": summary,
                    "structured": result.report.model_dump(),
                    "evidence_sources": len(result.evidence),
                    "domain_resolution": result.plan.context.get("domain_resolution"),
                    "artifacts": manifest["files"],
                    "report_id": manifest["report_id"],
                    "instruction": (
                        "Use the summary and structured data above in your deliverable. "
                        "Mention the generated files by name (report.md, data.json, CSV)."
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
                {"error": str(e), "report_type": report_type},
                {"type": "error", "tool": report_type, "agent": self.ROLE},
            )

    # ── Output ────────────────────────────────────────────────────────────────

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        base = super()._result(output, actions, delegations)
        if self._artifacts:
            base["artifacts"] = self._artifacts
            file_names = []
            for a in self._artifacts:
                file_names.extend(f["name"] for f in a.get("files", []))
            if file_names and "report.md" not in output:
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
        if hasattr(report, "findings") and report.findings:
            return "; ".join(f.headline for f in report.findings[:4])
        return getattr(report, "positioning", "")[:300] or "Research complete — see structured output."

    def _tool_find_contacts_at_company(self, args: dict):
        """Company → named people with addresses → the leads pipeline.

        This is the step that was missing between research and outreach: a list of
        target companies is real work, but nobody can email a company. Without a
        connected finder the honest answer is that it cannot be done — a guessed
        address bounces, and bounces are what get a sending domain blocked.
        """
        company_name = (args.get("company_name") or "").strip()
        if not company_name:
            return ({"error": "company_name required"},
                    {"type": "error", "tool": "find_contacts_at_company"})

        import asyncio
        from app.services.prospect_enrichment_service import ProspectEnrichmentService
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
                                "addresses from a name and domain — guessed addresses bounce, "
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
                                    "this means the provider has no one listed — not that the "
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
        self._publish_table(f"Contacts — {company_name[:40]}",
                            ["name", "title", "email", "verified"], rows)

        with_email = sum(1 for c in contacts if c.get("email"))
        return (
            {"success": True, "company": company_name, "provider": found.get("provider"),
             "contacts": contacts, "with_email": with_email, "saved_as_leads": saved,
             "instruction": "List who was found and which addresses are verified. Say clearly "
                            "how many have no address yet — those cannot be emailed. "
                            + (f"{saved} are now in the leads pipeline for sales to work."
                               if saved else "")},
            {"type": "contacts_found", "company": company_name, "count": len(contacts),
             "saved": saved, "agent": self.ROLE},
        )
