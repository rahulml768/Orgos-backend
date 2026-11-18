"""
Dynamic research engine - plans investigations via LLM, gathers evidence in parallel,
synthesises into validated structured reports. No hardcoded topic→query maps.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse


from app.agents.base import llm, GROQ_TEMPERATURE_CHAT, GROQ_TEMPERATURE_TOOL
from app.agents.marketing.schemas import OUTPUT_MODELS, Verdict, parse_report
from app.core.logger import get_logger

log = get_logger(__name__)

# Deliberately 5, not higher. A dossier's schema has ~8 evidence-backed sections, so more
# angles would cover more of them - but each angle fires up to 3 searches, and a dossier
# runs TWO per query (official-domain pass, then fallback). Measured: at 7 angles the burst
# tripped Tavily's rate limit 30 times mid-run and evidence collapsed from 19 hits to 4,
# giving a WORSE report (1 of 11 sections filled vs 8). Coverage is bounded by the search
# budget, not by this number - raising it without also throttling search concurrency makes
# results worse, not better.
MAX_ANGLES = 5
MAX_QUERIES_PER_ANGLE = 3
MAX_WORKERS = 4


@dataclass
class InvestigationAngle:
    key: str
    question: str
    queries: list[str]


@dataclass
class InvestigationPlan:
    title: str
    report_type: str
    angles: list[InvestigationAngle]
    constraints: list[str] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class EvidenceHit:
    angle_key: str
    query: str
    source_type: str
    text: str
    url: str | None = None
    title: str | None = None


@dataclass
class InvestigationResult:
    plan: InvestigationPlan
    evidence: list[EvidenceHit]
    report: Any
    report_type: str
    raw_synthesis: dict[str, Any]


class ResearchEngine:
    """
    Reusable pipeline for any research-shaped agent tool.
    Agents pass intent + report_type; the engine handles planning, gathering, synthesis.
    """

    def __init__(
        self,
        company_id: str,
        *,
        search_fn: Callable[[str, dict[str, Any]], dict],
        news_fn: Callable[[int], list[dict]] | None = None,
        memory_fn: Callable[[str, int], list[dict]] | None = None,
    ):
        self.company_id = company_id
        self._search = search_fn
        self._news = news_fn
        self._memory = memory_fn

    # Report types whose findings-shaped fields genuinely scale with evidence volume -
    # a research brief or competitor dossier with 15+ real hits needs more findings text
    # than a single completion can safely hold. claim_verdict and comparison_matrix stay
    # single-shot: their output size is bounded by the claim/options, not by evidence count.
    _CHUNKABLE_TYPES = {"research_brief", "competitor_dossier"}
    # Chunk on the number of angle GROUPS, not a raw hit count. What has to fit inside one
    # completion is the FINDINGS, and those scale with how many angles contributed evidence -
    # not with how many hits there were. Measured: 7 hits spread over 5 angles fell under the
    # old count-based gate (>9), went single-shot, and truncated to {} as soon as the prompt
    # asked for every distinct fact - publishing an empty dossier off excellent evidence.
    _CHUNK_MIN_GROUPS = 2

    def investigate(
        self,
        report_type: str,
        intent: str,
        context: dict[str, Any] | None = None,
    ) -> InvestigationResult:
        ctx = context or {}
        plan = self._plan(report_type, intent, ctx)
        evidence = self._gather(plan, intent)
        angle_groups = {h.angle_key or "general" for h in evidence}
        if report_type in self._CHUNKABLE_TYPES and len(angle_groups) >= self._CHUNK_MIN_GROUPS:
            structured, raw = self._synthesise_chunked(plan, evidence)
        else:
            structured, raw = self._synthesise(plan, evidence)
        structured = self._fill_details(self._hold_figures_to_sources(plan, structured, evidence))
        structured = self._enrich_structured(report_type, structured, plan, evidence)
        report = parse_report(report_type, structured)
        return InvestigationResult(
            plan=plan,
            evidence=evidence,
            report=report,
            report_type=report_type,
            raw_synthesis=raw,
        )

    @staticmethod
    def _page_key(url: Any) -> str:
        """One page however its address is written."""
        u = str(url or "").split("#", 1)[0].strip().rstrip("/").lower()
        return re.sub(r"^https?://(?:www\.)?", "", u)

    @staticmethod
    def _finding_text(item: Any) -> str:
        if isinstance(item, dict):
            return f"{item.get('headline') or ''}\n{item.get('detail') or ''}"
        return str(item or "")

    def _hold_figures_to_sources(self, plan: InvestigationPlan, data: dict[str, Any],
                                 evidence: list[EvidenceHit]) -> dict[str, Any]:
        """Every figure a finding states is in what it cites, at its scale - the page behind each
        source, and the excerpt quoted from it. A finding whose figure is not moves to the gaps as not
        confirmed. Lines of judgement (the summary, the takeaways, the SWOT) are held to the evidence
        and the findings kept. "<Rival> has raised $2.5 trillion in total funding" was published at
        high confidence, its digits read off a page that said nothing of the kind."""
        from app.services.content.figures import unsupported
        if not isinstance(data, dict):
            return data
        pages: dict[str, list[str]] = {}
        for h in evidence:
            if h.url:
                pages.setdefault(self._page_key(h.url), []).append(h.text or "")
        fields = OUTPUT_MODELS[plan.report_type].model_fields
        doubted: list[str] = []
        for name in fields:
            items = data.get(name)
            if name in self._WHOLE_REPORT_FIELDS or not isinstance(items, list) or not any(
                    isinstance(i, dict) and "headline" in i for i in items):
                continue
            kept = []
            for item in items:
                cited: list[str] = []
                for s in (item.get("sources") or []) if isinstance(item, dict) else []:
                    if isinstance(s, dict):
                        cited += pages.get(self._page_key(s.get("url")), []) + [str(s.get("excerpt") or "")]
                    elif isinstance(s, str):
                        cited += pages.get(self._page_key(s), [])
                missing = unsupported(self._finding_text(item), "\n".join(cited))
                if missing:
                    headline = (item.get("headline") if isinstance(item, dict) else item) or ""
                    doubted.append(f"Not confirmed: {str(headline).strip()[:200]} - {', '.join(missing[:3])} "
                                   "is not in the source it cites.")
                else:
                    kept.append(item)
            data[name] = kept
        known = "\n".join([h.text or "" for h in evidence]
                          + [self._finding_text(i) for name in fields if name not in self._WHOLE_REPORT_FIELDS
                             for i in (data.get(name) or []) if isinstance(data.get(name), list)])
        for name in ("executive_summary", "key_takeaways", "recommended_actions", "strengths",
                     "weaknesses", "opportunities", "threats", "counter_moves"):
            lines = data.get(name)
            if name in fields and isinstance(lines, list):
                data[name] = [line for line in lines if not unsupported(self._finding_text(line), known)]
        if doubted:
            log.info(f"figures not in their sources ({len(doubted)}): {doubted[:3]}")
            gaps_field = next((f for f in ("gaps", "caveats") if f in fields), "")
            if gaps_field:
                existing = data.get(gaps_field)
                existing = existing if isinstance(existing, list) else [existing] if existing else []
                data[gaps_field] = existing + [d for d in doubted if d not in existing]
        return data

    @staticmethod
    def _fill_details(data: dict[str, Any]) -> dict[str, Any]:
        """A finding with no detail says what its source says, quoted: a brief's findings were
        published as bare headlines, with nothing under them to read."""
        if not isinstance(data, dict):
            return data
        for items in data.values():
            for item in items if isinstance(items, list) else []:
                if not isinstance(item, dict) or "headline" not in item or str(item.get("detail") or "").strip():
                    continue
                quoted = next((s for s in item.get("sources") or []
                               if isinstance(s, dict) and str(s.get("excerpt") or "").strip()), None)
                if quoted:
                    label = str(quoted.get("label") or "The source").strip()
                    item["detail"] = f'{label}: "{" ".join(str(quoted["excerpt"]).split())}"'
        return data

    @staticmethod
    def _dedupe_list(items: list) -> list:
        """Drop repeats while keeping the first occurrence and the original order.

        Two shapes appear in these reports and each needs its own notion of "same":
        plain strings (channels, counter_moves) compare on their normalised text, and
        finding-shaped dicts compare on headline - the same finding reached from two
        angles is written twice with different wording in detail/sources, so comparing
        whole objects would never match it."""
        seen: set = set()
        out: list = []
        for it in items:
            if isinstance(it, dict):
                marker = " ".join(str(it.get("headline") or "").lower().split())
                if not marker:                      # no headline to compare on - keep it
                    out.append(it)
                    continue
            elif isinstance(it, str):
                marker = " ".join(it.lower().split())
            else:
                out.append(it)
                continue
            if marker in seen:
                continue
            seen.add(marker)
            out.append(it)
        return out

    def _synthesise_chunked(
        self,
        plan: InvestigationPlan,
        evidence: list[EvidenceHit],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Synthesise one angle's evidence at a time instead of all of it in one giant
        completion - measured live: a single-shot synthesis over 16-19 evidence hits
        truncated mid-JSON and the whole report came back blank. Splitting by angle keeps
        each completion small enough to never hit that ceiling, then the list-shaped
        fields (findings, overview, positioning, ...) are concatenated back together."""
        groups: dict[str, list[EvidenceHit]] = {}
        for h in evidence:
            groups.setdefault(h.angle_key or "general", []).append(h)

        # Each chunk fills only the evidence-backed fields; the judgement pass below owns the
        # rest, so no chunk spends its output budget on work that gets discarded.
        evidence_fields = [f for f in OUTPUT_MODELS[plan.report_type].model_fields
                           if f not in self._WHOLE_REPORT_FIELDS and f != "alerts"]
        results: dict[str, tuple[dict, dict]] = {}
        with ThreadPoolExecutor(max_workers=min(len(groups), MAX_WORKERS)) as pool:
            futures = {pool.submit(self._synthesise, plan, hits, evidence_fields): key
                       for key, hits in groups.items()}
            for fut in as_completed(futures):
                key = futures[fut]
                try:
                    results[key] = fut.result()
                except Exception as e:
                    log.warning(f"chunked synthesis failed for angle '{key}': {e}")

        schema_fields = OUTPUT_MODELS[plan.report_type].model_fields
        merged: dict[str, Any] = {}
        raw_all: dict[str, Any] = {}
        for key, (data, raw) in results.items():
            raw_all[key] = raw
            for field_name in schema_fields:
                # A whole-report judgement cannot be formed from one angle's slice, and every
                # chunk answers it anyway - so concatenating produced the same comparison grid
                # three times over (18 rows for 6 features), nine takeaways, and "AI
                # capabilities" scored twice. These are decided once, below, over everything.
                if field_name in self._WHOLE_REPORT_FIELDS:
                    continue
                val = (data or {}).get(field_name)
                if val is None:
                    continue
                if isinstance(val, list):
                    existing = merged.get(field_name)
                    if not isinstance(existing, list):
                        # An earlier chunk returned this field unwrapped - a single dict where
                        # a list belongs. Keep what it said rather than dropping it, and carry
                        # on appending; the schema's own coercion tolerates either shape.
                        merged[field_name] = [existing] if existing else []
                    merged[field_name].extend(v for v in val if v)
                elif not merged.get(field_name):
                    merged[field_name] = val

        # Angles overlap, so the same fact reaches several chunks and concatenation stacks
        # it up - a dossier listed Channels as "Website, Help Center, Website (self-serve),
        # Direct sales, Free tool downloads, Website, API". Deduped after the merge rather
        # than inside it, so a chunk that legitimately returns several distinct values is
        # untouched and only true repeats collapse.
        for field_name, val in list(merged.items()):
            if isinstance(val, list) and len(val) > 1:
                merged[field_name] = self._dedupe_list(val)

        # Before the judgement, so no summary is written over a figure its source does not state.
        merged = self._hold_figures_to_sources(plan, merged, evidence)
        judgement = self._synthesise_judgement(plan, merged)
        for field_name, val in judgement.items():
            if val:
                merged[field_name] = val
        if "executive_summary" in schema_fields and not merged.get("executive_summary"):
            # The judgement could not be formed: the strongest findings, named, rather than no summary.
            merged["executive_summary"] = [str(f.get("headline")) for f in merged.get("findings") or []
                                           if isinstance(f, dict) and f.get("headline")][:4]
        raw_all["_judgement"] = judgement
        return merged, raw_all

    # Fields that are a read of the WHOLE report rather than of one angle's evidence. They are
    # synthesised in a second pass over the merged findings, so each is decided exactly once.
    #: A brief's summary and actions too: concatenated from each angle, a summary ran to thirteen
    #: lines that said "no messaging pillars were found" and then listed one brand's three.
    _WHOLE_REPORT_FIELDS = frozenset({
        "scores", "comparison", "key_takeaways", "counter_moves", "action_plan",
        "strengths", "weaknesses", "opportunities", "threats", "moat", "recommendation",
        "executive_summary", "recommended_actions",
    })

    def _synthesise_judgement(self, plan: InvestigationPlan, merged: dict[str, Any]) -> dict[str, Any]:
        """Second pass: form the whole-report judgement over the findings the chunks produced.

        Runs on the merged FINDINGS, not on the raw evidence - by this point the facts are
        already extracted and deduplicated, so this completion stays small and the assessment
        sees the full picture instead of one angle's fifth of it."""
        model = OUTPUT_MODELS[plan.report_type]
        wanted = [f for f in self._WHOLE_REPORT_FIELDS if f in model.model_fields]
        if not wanted:
            return {}

        facts = {k: v for k, v in merged.items()
                 if v and k not in self._WHOLE_REPORT_FIELDS}
        if not facts:
            return {}

        schema = self._schema_for(plan.report_type, wanted)
        ours = str(plan.context.get("our_company") or "").strip()
        # Only the fields that speak for us are told about us. Told "nothing on file, put 'not on
        # file' in the grid", a brief with no grid summarised that line to the founder.
        about_us = bool(set(wanted) & {"comparison", "counter_moves", "action_plan", "key_takeaways"})
        prompt = (
            "You are a research analyst forming the JUDGEMENT half of a finished report. The "
            "facts below were already researched and cited - do not re-state them, assess them.\n"
            f"REPORT TYPE: {plan.report_type}\n"
            f"SUBJECT: {plan.context.get('competitor') or plan.title}\n\n"
            + ("" if not about_us else
               f"OUR COMPANY (for the comparison grid's 'us' column, counter_moves and the "
               f"action plan - treat as given):\n{ours[:1500]}\n\n" if ours else
               "OUR COMPANY: nothing on file. Put 'not on file' in the comparison grid's 'us' "
               "column and keep counter_moves generic - never guess what our product does.\n\n")
            + f"RESEARCHED FACTS (already sourced):\n{json.dumps(facts, ensure_ascii=False)[:9000]}\n\n"
            f"Return ONE JSON object with ONLY these keys: {', '.join(sorted(wanted))}.\n"
            f"Use EXACTLY these key names and shapes:\n{json.dumps(schema)}\n\n"
            "Rules:\n"
            "- THE SUBJECT IS THEM, NOT US. strengths, weaknesses, opportunities, threats, moat "
            "and scores are all about the COMPETITOR - their strengths, their weaknesses, the "
            "openings and risks THEY face, and their score on each dimension. A reader opening "
            "'Strengths' in a dossier about them expects to read about them. Measured on a real "
            "run: strengths came back as 'our AI platform delivers...', weaknesses as 'our brand "
            "is still emerging' and the scorecard mixed both companies in one table - which "
            "duplicated counter_moves and left the founder with no read on the competitor at "
            "all. Only these speak about us: the comparison grid's 'us' column, counter_moves, "
            "action_plan, and key_takeaways (which may close with what it means for us).\n"
            "- A claim about OUR COMPANY must be explicitly present in the stored facts above, "
            "including claims in key_takeaways and counter_moves. Never assume we have a broader "
            "integration suite, an established enterprise brand or security certification. "
            "Recommend building or verifying a capability when it is not on file.\n"
            "- Missing evidence about their integrations, brand or other capabilities means "
            "unknown, not a weakness. Do not turn an unresearched capability into an asserted "
            "gap or competitive advantage for us.\n"
            "- Each key appears ONCE and its entries must not repeat each other. Do not score "
            "the same dimension twice or list a capability twice.\n"
            "- An inference is not high confidence. Assessments you reasoned out get 'medium', "
            "or 'low' where the evidence barely supports them; 'high' is for a claim the facts "
            "state outright.\n"
            "- comparison rows are CAPABILITIES that can be answered yes/no/partial - a feature, "
            "a tool, an integration. 'Brand recognition' and 'cost savings' are not capabilities "
            "and do not belong in the grid; keep those as strengths or moat.\n"
            "- These are assessments: mark findings-shaped entries origin='inferred' with url "
            "null. Any FIGURE you cite must already appear in the facts above.\n"
            "- comparison: one row per capability that matters. 'competitor' describes THEM "
            "from the facts ('yes'/'no'/'partial'); 'us' comes only from OUR COMPANY above, "
            "else 'not on file'. Never put 'not on file' in the competitor column - if the "
            "facts do not mention a capability, say 'no evidence'.\n"
            "- scores: 0-10 per dimension WITH a rationale naming what it rests on. Only score "
            "dimensions the facts let you judge.\n"
            "- key_takeaways: 3-6 blunt, actionable lines - conclusions, not a recap.\n"
            + ("- action_plan: a 90-day plan against this competitor, each item in one of the "
               "horizons '0-30 days', '30-60 days', '60-90 days', with a one-line rationale "
               "tied to a fact above. Concrete moves, not aspirations.\n"
               if "action_plan" in wanted else "")
            + ("- executive_summary: 3-5 lines that answer the subject from the facts above, the "
               "most useful first - what was found, named. Where a part of the question has no "
               "evidence, say so in ONE line, last; never open on what was not found, never "
               "say nothing was found about something the facts do cover, and never describe "
               "the report itself.\n"
               if "executive_summary" in wanted else "")
            + ("- recommended_actions: 3-5 concrete next steps, each tied to a fact above.\n"
               if "recommended_actions" in wanted else "")
            + "- Output JSON only, no markdown fences."
        )
        # This one pass produces ELEVEN fields at once (the whole SWOT, the scorecard, the
        # comparison grid, the plan and the takeaways), so it needs a bigger budget than a
        # single-section synthesis. At 3800 it truncated and returned {}, and because every
        # judgement field is skipped during the chunk merge, the dossier published with all of
        # them empty - facts present, not a single conclusion.
        want = set(wanted)

        def _extract(data: dict | None) -> dict:
            """The wanted fields, tolerating one level of wrapping.

            Asked for eleven fields at once the model sometimes nests them under a key of
            its own ({"judgement": {...}}, {"assessment": {...}}). Filtering the top level
            alone then found nothing and the whole assessment was dropped, so the dossier
            published with every conclusion missing over a container name.
            """
            kept = {k: v for k, v in (data or {}).items() if k in want}
            if kept:
                return kept
            for v in (data or {}).values():
                if isinstance(v, dict):
                    inner = {k: iv for k, iv in v.items() if k in want}
                    if inner:
                        return inner
            return {}

        kept = _extract(self._llm_json(prompt, temperature=GROQ_TEMPERATURE_CHAT,
                                       max_tokens=6000))
        if not kept:
            # One retry. This single call produces every conclusion in the report - the
            # SWOT, the scorecard, the comparison grid, the plan and the takeaways - so
            # losing it to one truncated response or a stray fence costs the founder the
            # entire "so what" while the facts still look like a finished dossier. A
            # transient failure is worth one more attempt before shipping that.
            log.warning(f"judgement pass returned nothing for {plan.report_type} - retrying")
            kept = _extract(self._llm_json(
                prompt + "\n\nReturn the JSON object directly, with these keys at the top "
                         "level and nothing wrapping them: " + ", ".join(sorted(want)) + ".",
                temperature=GROQ_TEMPERATURE_CHAT, max_tokens=6000))
        if not kept:
            log.warning(f"judgement pass returned nothing for {plan.report_type} after retry - "
                        f"the report will carry facts but no conclusions")
        return kept

    @staticmethod
    def _schema_for(report_type: str, fields: list[str] | None) -> dict:
        """The output schema narrowed to `fields`, at FULL fidelity.

        Truncating the schema string instead (`json.dumps(schema)[:2500]`) cut the field
        definitions mid-way, so the model improvised its own keys - 'tier'/'price_per_month_usd'
        instead of a Finding, 'date' instead of 'period' - and every one failed validation.
        Worse, a run that improvised the shape also drifted on the values, inventing a $99 Lite
        tier that is really $129. Sending fewer fields WHOLE is both smaller and exact. $defs is
        kept because the nested models (Finding, SourceRef, TimelineEvent) are referenced."""
        schema = OUTPUT_MODELS[report_type].model_json_schema()
        if not fields:
            return schema
        props = schema.get("properties") or {}
        return {
            "type": "object",
            "properties": {k: v for k, v in props.items() if k in set(fields)},
            "$defs": schema.get("$defs", {}),
        }

    #: A template slot in a planned query - "[Company Name]", "{brand}", "<competitor>" - or a domain
    #: made up to stand for one.
    _PLACEHOLDER = re.compile(r"\[[^\]]{2,40}\]|\{[^}]{2,40}\}|<[^>]{2,40}>"
                              r"|\b(?:company|competitor|brand)(?:name|website|site)?\.com\b"
                              r"|[\"'](?:company|competitor|brand|product)\s?name[\"']"
                              r"|\bexample\.(?:com|org|net)\b", re.IGNORECASE)

    def _plan(self, report_type: str, intent: str, context: dict) -> InvestigationPlan:
        schema_hint = OUTPUT_MODELS[report_type].model_json_schema()
        # Looking up the competitor's facts never needs our own positioning.
        planner_context = {key: value for key, value in context.items()
                           if report_type != "competitor_dossier" or key != "our_company"}
        own = context.get("own_company")
        dossier = report_type == "competitor_dossier"
        own_rule = (f"OWN COMPANY: {own['name']} at {own.get('website') or 'domain not on file'}. "
                    f"Options {json.dumps(own['options'])} refer to the current workspace. "
                    "Its facts are already on file: do not search its name, identity, headquarters "
                    "or competitors. Research only the OTHER named options. Do not replace the "
                    "requested options with competitors discovered for a same-name business.\n"
                    if isinstance(own, dict) else "")
        prompt = (
            "You are a senior research planner. Design an investigation plan as JSON only.\n"
            f"REPORT TYPE: {report_type}\n"
            f"INTENT: {intent}\n"
            f"{own_rule}"
            f"CONTEXT: {json.dumps(planner_context, ensure_ascii=False)[:1200]}\n"
            f"TARGET OUTPUT SCHEMA (for synthesis later): {json.dumps(schema_hint)[:2000]}\n\n"
            "Return JSON:\n"
            "{\n"
            '  "title": "what the FINISHED report is called on its cover - the subject plus the '
            "kind of report (e.g. 'Ahrefs Competitor Dossier'). This is the deliverable's own "
            "name, shown to the reader and used for its filename, so it must never describe the "
            'research process that produces it",\n'
            '  "angles": [\n'
            '    {"key": "snake_case_id", "question": "what we need to learn", '
            '"queries": ["specific web search query 1", "..."]}\n'
            "  ],\n"
            '  "constraints": ["e.g. no invented revenue numbers", "..."]\n'
            "}\n"
            "SPEND YOUR ANGLES ON WHAT NEEDS LOOKING UP. Many schema fields are ASSESSMENTS the "
            "synthesis reasons out from whatever evidence you gather - a dossier's strengths, "
            "weaknesses, opportunities, threats, moat, scores, comparison, counter_moves and "
            "key_takeaways all come from thinking about the facts, not from a search. Do NOT "
            "plan an angle for those; you would spend the budget and get back opinion pieces. "
            + ("Spend every angle on the FACTS instead: what the company is (founding, HQ, "
               "ownership), the hard numbers (traffic, headcount, funding, revenue estimate, tech "
               "stack, hiring, top countries, customers, integrations), positioning, the product "
               "line, pricing, and dated recent moves for the timeline.\n" if dossier else
               "Spend every angle on the facts the INTENT asks about. A question about a market or "
               "about several companies is researched across them by name - who they are, what each "
               "says it offers and to whom - never as one unnamed company's profile.\n")
            + "Every query is a search a person would type: real names and terms only, never a "
            "placeholder such as [Company Name] or a made-up domain.\n"
            f"Rules: 2-{MAX_ANGLES} angles; each angle 1-{MAX_QUERIES_PER_ANGLE} queries; "
            "ONE QUESTION, ONE QUERY - across the WHOLE plan, never spend two queries "
            "restating the same question with different qualifiers. Measured on a real run: "
            "'Ahrefs revenue 2023', 'Ahrefs revenue', 'Ahrefs revenue site:crunchbase.com' and "
            "'Ahrefs revenue 2023 Crunchbase' were all planned for one fact - four API calls "
            "for one answer. Each query must seek a fact no other query is already seeking; "
            "pick the single best phrasing and move on. The search budget is finite and every "
            "wasted call is a section of the report that gets no evidence at all.\n"
            "queries must be specific to the intent and context; no generic queries. Look at every "
            "top-level field in the target output schema and plan an angle for each one that needs "
            "live evidence (e.g. a dossier needs separate angles for products & features, pricing, "
            "target audience/customers, and positioning) - don't collapse the whole report into "
            "one or two angles.\n"
            + ("" if not dossier else
               "The FIRST angle of a dossier covers the company itself, and it must go after the HARD "
               "NUMBERS a founder sizes a rival by - headquarters and legal entity, founding year, "
               "funding raised, headcount, revenue estimate, named customers - not just a line about "
               "what the company says it is. Those metrics live on different pages from the marketing "
               "copy (about/company pages, Crunchbase, LinkedIn, press coverage), so spend that "
               "angle's queries reaching them. Skip it and the report's company-metrics section comes "
               "back empty even though the rest is full.")
        )
        data = self._llm_json(prompt, temperature=GROQ_TEMPERATURE_TOOL)
        angles = []
        for a in (data.get("angles") or [])[:MAX_ANGLES]:
            # A template left in a query is searched as written: '"[Company Name]" employees' found
            # some company's LinkedIn page, and its headcount and VMware work became the brief.
            queries = [str(q).strip() for q in (a.get("queries") or [])
                       if str(q).strip() and not self._PLACEHOLDER.search(str(q))]
            if not queries:
                continue
            angles.append(InvestigationAngle(
                key=str(a.get("key") or f"angle_{len(angles)}"),
                question=str(a.get("question") or ""),
                queries=queries[:MAX_QUERIES_PER_ANGLE],
            ))
        if not angles:
            angles = [InvestigationAngle(key="primary", question=intent, queries=[intent[:120]])]
        return InvestigationPlan(
            title=str(data.get("title") or intent[:80]),
            report_type=report_type,
            angles=angles,
            constraints=[str(c) for c in (data.get("constraints") or [])],
            context=context,
        )

    def _gather(self, plan: InvestigationPlan, intent: str) -> list[EvidenceHit]:
        from app.agents.marketing.research_identity import profile_text, references_own_company

        hits: list[EvidenceHit] = []
        jobs: list[tuple[str, str, str, Callable[[], list[EvidenceHit]]]] = []
        own = plan.context.get("own_company")
        if own:
            hits.append(EvidenceHit(angle_key="workspace_identity", query="stored tenant profile",
                                    source_type="workspace", text=profile_text(own),
                                    title=f"Stored workspace profile: {own['name']}"))

        for angle in plan.angles:
            for q in angle.queries:
                if own and references_own_company(q, own):
                    continue      # own identity comes only from the tenant's stored facts
                if plan.report_type == "competitor_dossier" and plan.context.get("trusted_domains"):
                    jobs.append((
                        angle.key, q, "web",
                        lambda query=q, p=plan: self._search_web_competitor(query, p),
                    ))
                else:
                    jobs.append((angle.key, q, "web", lambda query=q, p=plan: self._search_web(query, p)))

        if self._news and not own:
            jobs.append(("industry_news", intent, "news", lambda: self._search_news(7)))

        if self._memory and not own:
            jobs.append(("prior_work", intent, "memory", lambda: self._search_memory(intent)))

        # Compared companies whose own sites were found while search was refused.
        for name, host in (plan.context.get("option_sites") or {}).items():
            jobs.append(("web", f"read {host}", "web",
                         lambda n=name, h=host: self._read_site(n, h)))

        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            futures = {
                pool.submit(fn): (angle_key, query, source_type)
                for angle_key, query, source_type, fn in jobs
            }
            for fut in as_completed(futures):
                angle_key, query, source_type = futures[fut]
                try:
                    got = fut.result()
                    # Stamp the angle this hit was actually gathered FOR. _hits_from_search_out
                    # hardcodes angle_key="web" (it has no idea which angle asked), and this
                    # loop used to throw the real key away - so every web hit from every angle
                    # collapsed into one "web" group. Measured live on an Ahrefs dossier: 14
                    # rich web hits (~24KB) all landed in a single synthesis chunk, which
                    # truncated and returned {}, while the tiny 4-hit memory group synthesised
                    # fine - so the published dossier was built from STALE MEMORY ONLY, cited
                    # 0 sources, and left 9 of 11 sections empty, despite excellent live
                    # evidence sitting right there. Per-angle keys keep each chunk small.
                    for h in got:
                        if own and references_own_company(f"{h.title or ''}\n{h.text}", own):
                            continue
                        if h.source_type not in ("news", "memory"):
                            h.angle_key = angle_key
                        hits.append(h)
                except Exception as e:
                    log.warning(f"evidence gather failed [{source_type}] {query[:40]}: {e}")
        return hits

    # Every query the planner writes is a precise lookup of a NAMED thing - a competitor, a
    # price, a claim, a market figure - so searches run in factual mode. The contextual mode
    # is built for our own market/trend reading: it appends OUR company's profile terms to
    # the query, restricts results to OUR trusted_sources, and re-ranks by how well a page
    # aligns with us. Pointed at an external subject all three work against the search - a
    # competitor's own site is not in our trusted sources and scores 0 on alignment, yet it
    # is exactly the page we want. Left on the default, a dossier on Ahrefs came back with
    # zero web sources and was written from prior-work memory alone.
    _FACTUAL = {"factual": True}

    def _search_web(self, query: str, plan: InvestigationPlan, opts: dict[str, Any] | None = None) -> list[EvidenceHit]:
        out = self._search(query, {**self._FACTUAL, **(opts or {})})
        return self._hits_from_search_out(query, out, source_type="web")

    def _search_web_competitor(self, query: str, plan: InvestigationPlan) -> list[EvidenceHit]:
        domains = plan.context.get("trusted_domains") or []
        official = self._hits_from_search_out(
            query,
            self._search(query, {**self._FACTUAL, "include_domains": domains}),
            source_type="web_official",
        )
        if official:
            return official
        return self._search_web(query, plan, {"include_domains": []}) or self._read_own_site(plan)

    def _read_own_site(self, plan: InvestigationPlan) -> list[EvidenceHit]:
        """The competitor's own pages, read directly - for when search returns nothing. A
        refused search left a dossier with no evidence about a site one request away."""
        domains = plan.context.get("trusted_domains") or []
        if not domains:
            return []
        return self._read_site(plan.context.get("competitor") or domains[0], domains[0])

    def _read_site(self, name: str, host: str) -> list[EvidenceHit]:
        """One company's own pages as evidence, read once per investigation."""
        import threading
        lock = self.__dict__.setdefault("_site_lock", threading.Lock())
        with lock:
            done = self.__dict__.setdefault("_sites_read", set())
            if host in done:
                return []
            done.add(host)
        try:
            from app.services.seo.website_crawler import WebsiteCrawler
            crawl = WebsiteCrawler().crawl(f"https://{host}")
        except Exception as e:  # noqa: BLE001
            log.warning(f"own-site read failed for {host}: {e}")
            return []
        text = (crawl.get("combined_text") or "").strip()
        if not text:
            return []
        return [EvidenceHit(angle_key="web", query=f"read {host} directly",
                            source_type="web_official", text=text[:6000],
                            url=f"https://{host}", title=f"{name} - its own website")]

    def _hits_from_search_out(self, query: str, out: dict, *, source_type: str) -> list[EvidenceHit]:
        used = out.get("query_used") or query
        # One hit PER RESULT, each carrying its own title and url - the same shape news
        # evidence has always had. Previously every result of a search was flattened into a
        # single blob with url=None, so the only identifier in the evidence header was the
        # internal label ("web_official-2") and the real urls were buried in the body text.
        # The model then cited inconsistently: some findings named the actual page and
        # carried a link, others fell back to quoting that internal id with no url at all -
        # and a source with no url is not counted in "Sources Cited", so a 22-finding
        # dossier reported only 10. Giving each result its own header line removes the
        # guesswork entirely.
        items = out.get("items") or []
        # The search backend's own AI summary of the query is not a search result: it has
        # no URL and can be flatly wrong (asked for Ahrefs' founding year it answered 2018;
        # the real one is 2010). It is flagged `unsourced` at the source and ranked last so
        # nothing would cite it - but nothing enforced that, and the dossier cited it three
        # times, printing "Unsourced AI summary of the query" as the source under an
        # OFFICIAL badge at HIGH confidence, because source_type is assigned per search
        # rather than per result. It never becomes evidence now; it stays available for
        # conversational answers, which is what it is good for.
        hits = [
            EvidenceHit(
                angle_key="web",
                query=used,
                source_type=source_type,
                text=(it.get("content") or "")[:1200],
                url=it.get("url") or None,
                title=(it.get("title") or "").strip() or None,
            )
            for it in items
            if (it.get("content") or "").strip() and not it.get("unsourced")
        ]
        if hits:
            return hits
        # Fallback for any caller that returns only the formatted blob (no structured
        # items) - keeps older/other search backends working exactly as before.
        text = out.get("results") or ""
        # "Web search is unavailable right now" is why there is no evidence, not evidence.
        from app.core.tavily_client import unavailable_reason
        if not text or text.startswith("No relevant") or text == unavailable_reason():
            return []
        return [EvidenceHit(
            angle_key="web",
            query=used,
            source_type=source_type,
            text=text[:2500],
        )]

    def _search_news(self, days: int) -> list[EvidenceHit]:
        rows = self._news(days) or []
        return [
            EvidenceHit(
                angle_key="industry_news",
                query=f"trusted news last {days}d",
                source_type="news",
                text=(r.get("summary") or r.get("title") or "")[:500],
                url=r.get("url"),
                title=r.get("title"),
            )
            for r in rows[:8]
        ]

    def _search_memory(self, query: str) -> list[EvidenceHit]:
        rows = self._memory(query, 4) or []
        return [
            EvidenceHit(
                angle_key="prior_work",
                query=query,
                source_type="memory",
                text=(r.get("content") or "")[:400],
                title=r.get("title"),
            )
            for r in rows if r.get("content")
        ]

    def _synthesise(
        self,
        plan: InvestigationPlan,
        evidence: list[EvidenceHit],
        only_fields: list[str] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """`only_fields` narrows what this completion must return. Chunked runs use it to ask
        for the EVIDENCE fields alone: left to fill the whole schema, every chunk also spent
        its budget on scores, the comparison grid and the takeaways - work that the judgement
        pass redoes and the merge throws away - and truncated before finishing the facts,
        publishing an empty dossier off eleven good evidence hits."""
        evidence_block = self._format_evidence(evidence)
        constraints = "\n".join(f"- {c}" for c in plan.constraints) or (
            "- Never invent exact revenue or statistics not in evidence."
        )
        schema = self._schema_for(plan.report_type, only_fields)
        # Our own product, for the comparison grid's "us" column and for counter_moves. Only
        # what is genuinely on file - absent means the synthesis is told to say "not on file"
        # rather than guess, because a wrong claim about our OWN product is the one error the
        # founder spots instantly and it discredits every sourced finding around it.
        ours = str(plan.context.get("our_company") or "").strip()
        own = plan.context.get("own_company")
        identity_rule = (f"The options {json.dumps(own['options'])} identify OUR COMPANY, {own['name']}. "
                         "For those rows and every claim about us, use ONLY workspace evidence and "
                         "the stored company facts above. Web snippets about another same-name "
                         "company do not describe us. Unknown headquarters, prices, competitors "
                         "and features stay 'not on file'. Keep exactly the requested options.\n"
                         if isinstance(own, dict) else "")
        our_block = (
            f"OUR COMPANY (for the comparison grid's 'us' column and counter_moves - treat as "
            f"given, never search for it):\n{ours[:1500]}\n\n"
            if ours else
            "OUR COMPANY: nothing on file. Put 'not on file' in the comparison grid's 'us' "
            "column - do NOT guess what our own product does.\n\n"
        )
        competitor_rule = ""
        if plan.report_type == "competitor_dossier":
            subject = plan.context.get("competitor") or plan.title
            competitor_rule = (
                f"SUBJECT: {subject}. Every factual section describes this competitor only. "
                "Our company description, positioning and earlier brand work are not evidence "
                "about this subject; never relabel them as the competitor's facts.\n"
            )
            if only_fields and not self._WHOLE_REPORT_FIELDS.intersection(only_fields):
                # The judgement pass alone needs our company for the "us" column.
                # Keeping our category in factual chunks contaminated rival positioning.
                our_block = ""
        prompt = (
            "You are a research analyst producing a structured report from evidence ONLY.\n"
            f"REPORT TYPE: {plan.report_type}\n"
            f"TITLE: {plan.title}\n"
            f"{competitor_rule}"
            f"CONSTRAINTS:\n{constraints}\n\n"
            f"{our_block}"
            f"{identity_rule}"
            f"EVIDENCE (only source of facts):\n{evidence_block}\n\n"
            + (f"Return a single JSON object with ONLY these keys: {', '.join(only_fields)}. "
               f"Use EXACTLY the key names and shapes below - do not invent your own.\n"
               f"{json.dumps(schema)}\n\n"
               if only_fields else
               f"Return a single JSON object matching this schema:\n{json.dumps(schema)}\n\n")
            + "Rules:\n"
            "- Every finding must map to evidence; tag confidence high/medium/low honestly.\n"
            "- If evidence is thin, list gaps - do not fill with training knowledge.\n"
            "- HEADLINE IS THE CLAIM, NOT THE TOPIC. 'Starter tier is $29/mo' and 'Founded in "
            "2010, HQ in Singapore' are findings. 'Pricing plans' and 'Company overview' are "
            "section labels that tell the reader nothing - never reuse the angle's name or the "
            "field's name as a headline. The headline alone must carry the fact, because that is "
            "what gets shown in summaries and hand-backs.\n"
            "- EXTRACT EVERY DISTINCT FACT THAT SERVES THIS REPORT - do NOT stop at one finding "
            "per section. One pricing page carries a finding per tier; one about page carries "
            "founding, HQ, ownership and size as separate findings; one product page carries a "
            "finding per tool. A single excerpt normally yields SEVERAL findings, and returning "
            "one throws away most of what was retrieved.\n"
            "- CHECK WHO A NUMBER IS ABOUT BEFORE YOU ATTRIBUTE IT. A figure printed on a "
            "company's own blog is very often about someone else - their how-to guides, "
            "benchmarks and case studies are full of other companies' headcounts, traffic and "
            "revenue. Take a number as theirs ONLY when the sentence says so. Measured on a real "
            "run: '1,062 staff' was lifted from their competitive-intelligence tutorial and "
            "published as their own headcount at high confidence, when they have around 200; a "
            "founding year was taken the same way and was eight years out. If the excerpt does "
            "not name the subject as the owner of the figure, leave it out.\n"
            "- A DATED BLOG POST IS NOT A STRATEGIC MOVE. The timeline is for launches, pricing "
            "changes, funding, acquisitions and repositioning - not for when an article happened "
            "to be published. 'Published a blog post about event marketing' tells a founder "
            "nothing and crowds out the moves that matter.\n"
            "- BUT MINE ONLY WHAT THE SECTION IS FOR. Searches return whatever pages ranked, and "
            "some will be off-target - a privacy policy, cookie or legal page, a generic how-to "
            "article, an unrelated free tool. Those are not intelligence about the company: what "
            "personal data they collect or their legal entity identifier tells a founder nothing "
            "about a competitor. Skip that evidence entirely rather than mining it for facts. A "
            "dossier's overview means the company AS A BUSINESS - founding, HQ, ownership, "
            "funding, headcount, revenue, scale.\n"
            "- 'findings' IS THE LEFTOVER DRAWER, NOT A SUMMARY. Put a fact there ONLY when no "
            "named section fits it. A claim already placed in overview, products, pricing or "
            "audience must not be restated there - a run repeated 'operates as a SaaS marketing "
            "platform', 'core product suite includes...' and 'primary audience is marketers' as "
            "Additional Findings, so the founder read the same report twice. If nothing is left "
            "over, return it empty.\n"
            "- NEVER EMIT AN ABSENCE AS A FINDING. 'Pricing not disclosed in available sources' "
            "is not a finding - rendered with a confidence badge it reads like a researched "
            "conclusion. If a section has no evidence, return it EMPTY; the missing section says "
            "it honestly on its own.\n"
            "- For claim_verdict: safe_to_cite is true ONLY when verdict is verified with strong evidence.\n"
            "- For competitor_dossier: prefer web_official evidence; tag confidence higher when from official domains.\n"
            "- Each evidence block starts with a header line carrying its own 'url=' and "
            "'title='. Copy SourceRef.url EXACTLY from the url= of the block the claim came "
            "from, and never invent one; a block with no url= gets url null.\n"
            "- SourceRef.label is the HUMAN NAME of the page - use the block's title=, or a "
            "short description of it ('Ahrefs pricing page'). NEVER put the bracketed evidence "
            "id ('web_official-2', 'memory-1') in label: that is an internal marker, it means "
            "nothing to the reader, and it signals you did not identify the actual source.\n"
            "- Fill SourceRef.excerpt with the SHORT VERBATIM span from that evidence which "
            "actually states the claim - copied word for word, one or two sentences, never "
            "paraphrased or stitched from two places. The reader can open this quote next to the "
            "claim, so it is what turns a citation into something checkable. No exact span means "
            "no excerpt; do not compose one.\n"
            "- Set SourceRef.origin from the evidence label prefix: 'official' for web_official-N, "
            "'third_party' for web-N/news-N, 'prior_work' for memory-N, 'inferred' ONLY for your "
            "own reasoning not tied to one excerpt (and then url stays null).\n"
            "- memory-N is OUR OWN EARLIER REPORT, not a source. Labelling it third_party made a "
            "dossier cite itself as independent corroboration, so a claim we got wrong once was "
            "re-confirmed at high confidence every run after. It is only ever 'prior_work', it "
            "can never carry high confidence on its own, and its why_we_believe must say the "
            "claim is carried over from earlier work and was NOT re-verified this run. If "
            "current evidence supports the same claim, cite that evidence instead.\n"
            "- Fill why_we_believe with one honest line on why the claim is trusted, e.g. 'confirmed "
            "independently by 2 official pages' or 'single third-party mention, not corroborated'.\n"
            "- Fill detail with one or two sentences saying exactly what the evidence states behind "
            "the headline - its wording, its figure and whose it is. A finding with no detail is a "
            "headline nobody can check; never leave it empty.\n"
            "- A figure is copied as the evidence writes it, with its unit and scale: a source's "
            "'$2.5M' is never '$2.5 billion'. A figure that is not in the evidence block you cite is "
            "removed by code, with its finding.\n"
            "- When two sources disagree (different prices, dates, figures), put the disagreeing one(s) "
            "in conflicting_sources with a conflict_note explaining the discrepancy - never silently "
            "pick one.\n"
            "- firmographics is where the hard sizing numbers go - traffic, headcount, funding, "
            "revenue estimate, tech stack, hiring trend, top countries, named customers, "
            "integrations. These are the figures most easily invented, so each one carries its "
            "source or does not appear. A range or an 'estimated' figure is fine when the source "
            "says so; a precise number with no source is not. Omit what the evidence lacks - "
            "there is no obligation to produce all nine.\n"
            "- timeline is their trajectory: one entry per dated move, newest first. Use the "
            "period the evidence actually states ('2024', 'Q3 2025', 'Apr 2023') and never "
            "sharpen it beyond that. No date in the evidence means no entry.\n"
            "- scores are OUR 0-10 read of the competitor per dimension (e.g. data depth, AI, UX, "
            "pricing value, automation, reporting, support). Every score needs a rationale "
            "pointing at what you actually found - a bare number reads as measured data. Score "
            "ONLY dimensions the evidence lets you judge: no evidence about their UX means no UX "
            "score, not a 5/10 placeholder. Pick the dimensions that fit this competitor.\n"
            "- comparison is the feature grid the founder scans: one row per capability that "
            "matters, with a short verdict per column ('yes' / 'no' / 'partial'). The "
            "'competitor' column comes from the evidence. The 'us' column comes ONLY from the "
            "OUR COMPANY block if one is given above - if it is absent or silent on a feature, "
            "put 'not on file'. NEVER guess what our own product does; a wrong claim about "
            "ourselves is the one error the founder will spot instantly and it discredits the "
            "whole report.\n"
            "- key_takeaways is the 'so what' - 3-6 blunt lines a founder can act on, drawn from "
            "everything above ('weak in social', 'investing heavily in AI', 'pricing is high at "
            "the top end'). Conclusions, not a summary of what the report contains.\n"
            "- Some schema fields are OUR OWN JUDGEMENT, not facts to look up - a dossier's "
            "counter_moves is where WE can win, and no search result will ever contain it. The "
            "whole SWOT works the same way: no page says 'our weakness is X', you conclude "
            "strengths, weaknesses, opportunities, threats and moat from the pricing, product, "
            "positioning and timeline evidence you gathered. moat is specifically what would be "
            "HARD for anyone to copy (owned infrastructure, data scale, brand, switching costs) "
            "as opposed to a feature a rival could ship next quarter. Derive all of these from "
            "the evidence you do have and mark each one origin='inferred' with url null. Leaving "
            "them empty because no source states them outright is wrong - but so is inventing a "
            "FACT this way; inferred is for reasoning, never for numbers. Any figure inside an "
            "assessment still needs its own source.\n"
            "- Output JSON only, no markdown fences."
        )
        data = self._llm_json(prompt, temperature=GROQ_TEMPERATURE_CHAT)
        return data, data

    def _enrich_structured(
        self,
        report_type: str,
        data: dict[str, Any],
        plan: InvestigationPlan,
        evidence: list[EvidenceHit],
    ) -> dict[str, Any]:
        """Merge context defaults and minimal fallbacks when synthesis is partial."""
        from app.agents.marketing.research_provenance import bind_sources
        data = bind_sources(data, evidence)
        ctx = plan.context
        if not data.get("title") and plan.title:
            data["title"] = plan.title
        if report_type == "competitor_dossier" and not data.get("competitor"):
            data["competitor"] = ctx.get("competitor", plan.title)
        if report_type == "claim_verdict":
            data.setdefault("claim", ctx.get("claim", plan.title))
            data.setdefault("verdict", Verdict.INCONCLUSIVE.value)
            data.setdefault("summary", "Insufficient structured synthesis - see evidence gaps.")
            data.setdefault("safe_to_cite", False)
        if report_type == "comparison_matrix":
            options = ctx.get("options") or []
            if not data.get("rows") and options:
                data["rows"] = [
                    {"option": o, "best_for": "", "pros": [], "cons": [], "evidence_strength": "low", "notes": ""}
                    for o in options
                ]
            own = ctx.get("own_company")
            if own:
                from app.agents.marketing.research_identity import profile_text, references_own_company

                # Synthesis cannot replace our row with a public namesake, or introduce
                # the namesake's competitors as if they were the requested options.
                requested = {str(option).casefold() for option in options}
                own_labels = {str(option).casefold() for option in own["options"]}
                rows = [row for row in data.get("rows") or [] if isinstance(row, dict)
                        and str(row.get("option") or "").casefold() in requested
                        and str(row.get("option") or "").casefold() not in own_labels]
                # One line in the table; the whole profile stays in our finding's detail. Pasted into
                # this cell, it filled a founder's matrix with "Pricing: NOT STATED" and a page of
                # site extracts.
                said = str(own.get("description") or own.get("industry") or "").strip()
                rows += [{"option": option, "best_for": "", "pros": [], "cons": [],
                          "evidence_strength": "high",
                          "notes": (f"Us, from our stored workspace profile: {said}" if said else
                                    "Us - beyond the name, nothing about us is on file in the workspace "
                                    "profile, so nothing is claimed.")}
                         for option in own["options"]]
                by_option = {str(row["option"]).casefold(): row for row in rows}
                data["rows"] = [by_option.get(str(option).casefold()) or {
                    "option": option, "best_for": "", "pros": [], "cons": [],
                    "evidence_strength": "low", "notes": "No structured comparison was returned for this option."}
                    for option in options]
                findings = data.get("findings") or []
                findings = findings if isinstance(findings, list) else [findings]
                external = {"aliases": [option for option in options
                                        if str(option).casefold() not in own_labels]}
                data["findings"] = [finding for finding in findings
                                    if isinstance(finding, dict) and not references_own_company(
                                        f"{finding.get('headline') or ''}\n{finding.get('detail') or ''}", own)
                                    and references_own_company(
                                        f"{finding.get('headline') or ''}\n{finding.get('detail') or ''}", external)]
                # Findings that compare against us are dropped above, which on "how are we
                # different from these two rivals" was every one of them: the founder was
                # shown one line, ours, over a table whose rival rows were filled
                # from their own sites. Each other option says what its row says.
                for row in data["rows"]:
                    option = str(row.get("option") or "")
                    best_for = str(row.get("best_for") or "").strip()
                    # With best_for left empty, a row's own pros still say what it stands on: on a
                    # five-brand matrix every best_for was empty and the only finding left was ours.
                    lead = (f"best for {best_for}" if best_for else
                            next((self._uncite(str(p)) for p in row.get("pros") or [] if str(p).strip()), ""))
                    if (not lead or option.casefold() in own_labels
                            or any(option.casefold() in str(f.get("headline") or "").casefold()
                                   for f in data["findings"])):
                        continue
                    hit = next((e for e in evidence if e.url and option.casefold()
                                in str(e.title or "").casefold()), None)
                    data["findings"].append({
                        "headline": f"{option}: {lead}"[:300],
                        "detail": "; ".join(self._uncite(str(p)) for p in (row.get("pros") or [])[:3]),
                        "confidence": (str(row.get("evidence_strength") or "").lower()
                                       if str(row.get("evidence_strength") or "").lower()
                                       in ("high", "medium", "low") else "medium"),
                        "sources": ([{"label": hit.title, "source_type": hit.source_type,
                                      "url": hit.url, "origin": "official",
                                      "excerpt": (hit.text or "")[:200]}] if hit else [])})
                recommendation = str(data.get("recommendation") or "")
                if recommendation and (references_own_company(recommendation, own)
                                       or not references_own_company(recommendation, external)):
                    data["recommendation"] = (f"For {own['name']}, use the stored workspace profile; facts "
                                              "not present there remain not on file. Compare the other "
                                              "options using their cited evidence.")
                # Without a description there is nothing to say about us: "<Us>: Company identity is
                # on file." was the one headline a founder's matrix handed back.
                summary = own.get("description") or own.get("industry") or ""
                if summary:
                    data["findings"].append({"headline": f"{own['name']}: {summary}"[:300],
                                             "detail": profile_text(own), "confidence": "high",
                                             "sources": [{"label": f"Stored workspace profile: {own['name']}",
                                                          "source_type": "workspace", "url": None,
                                                          "origin": "prior_work", "excerpt": summary}]})
            for row in data.get("rows") or []:
                if isinstance(row, dict):
                    for side in ("pros", "cons"):
                        row[side] = [self._cite(str(p), evidence) for p in row.get(side) or [] if str(p).strip()]
                    for field_name in ("best_for", "notes"):
                        if isinstance(row.get(field_name), str):
                            row[field_name] = self._cite(row[field_name], evidence)
            data.setdefault("criteria", ctx.get("criteria") or [])
        # Generalized "synthesis produced nothing usable" fallback - covers ANY report type
        # with a `findings` list (research_brief, competitor_dossier, comparison_matrix all
        # have one), not just research_brief. Live bug this fixes: a competitor_dossier with
        # evidence_count=19 (real searches/scrapes/PDF reads, ~166s of real work) published
        # with EVERY section empty (0 findings, 0 sources) and no error anywhere - because
        # the old check only ever looked at research_brief's `findings` field, so a dossier
        # whose own list fields (overview, positioning, products, ...) all came back empty
        # got no fallback message at all, just silence. The real test is whether ANY
        # list-shaped field in THIS type's own schema has content - a dossier that filled
        # pricing_signals but left findings empty is genuinely fine and untouched here.
        schema_fields = OUTPUT_MODELS[report_type].model_fields
        has_any_list_content = any(
            isinstance(data.get(fname), list) and data.get(fname)
            for fname in schema_fields
        )
        # ...but "has content" is not the same as "has findings". When every search fails
        # (provider quota/outage), the model doesn't return empty lists - it politely FILLS
        # every section with placeholder findings that say "no source found in provided
        # evidence", each citing nothing. Live: a dossier rendered "8 Findings / 0 Sources
        # Cited", eight sections deep, every one of them an admission it found nothing. That
        # reads as a real report at a glance and is worse than an obvious failure. So a
        # With no retrieved evidence, even model-supplied citations are unverified.
        # Collapse the run to the honest message, regardless of how it was padded.
        if has_any_list_content and not evidence:
            has_any_list_content = False
            for fname in schema_fields:
                if isinstance(data.get(fname), list):
                    data[fname] = []
            if report_type == "claim_verdict":
                data["caveats"] = ["No live evidence was retrieved for this investigation."]
                data["summary"] = "The claim could not be verified without retrieved evidence."
        if not has_any_list_content and "findings" in schema_fields:
            if evidence:
                note = (
                    f"{len(evidence)} source(s) were gathered but could not be structured into "
                    "this report - this is a synthesis failure, not an absence of findings. "
                    "Retry the request."
                )
            else:
                note = "No live evidence was retrieved for this investigation."
            # Assign, don't setdefault. setdefault only fills a MISSING key - but the real
            # failure shape is the model returning every key present with an empty list
            # ({"findings": [], "overview": [], ...}), where setdefault is a silent no-op and
            # the blank report publishes as "ready" anyway. Verified both shapes directly.
            data["findings"] = [{"headline": note, "confidence": "low"}]
            if "executive_summary" in schema_fields:
                data["executive_summary"] = [note]
            if "gaps" in schema_fields:
                data["gaps"] = [note]
        return data

    #: An evidence id the synthesis copied into a line ("... - source: web-15"), hyphen written
    #: either way. It means nothing to a reader; the page it stands for does.
    _CITED_IDS = re.compile(
        r"\s*[–—-]?\s*\(?\bsources?:\s*((?:[a-z_]+[‑-]\d+)(?:\s*(?:,|and)\s*[a-z_]+[‑-]\d+)*)\)?"
        r"|\s*\(((?:[a-z_]+[‑-]\d+)(?:\s*(?:,|and)\s*[a-z_]+[‑-]\d+)*)\)", re.IGNORECASE)

    @classmethod
    def _uncite(cls, text: str) -> str:
        """The line without the evidence ids in it."""
        return cls._CITED_IDS.sub("", text or "").strip()

    @classmethod
    def _cite(cls, text: str, evidence: list[EvidenceHit]) -> str:
        """The line with each run of evidence ids it names turned into links to those pages, in the
        order `_format_evidence` numbered them; an id with no page behind it is dropped."""
        def links(m: re.Match) -> str:
            found: list[tuple[str, str]] = []
            for kind, n in re.findall(r"([a-z_]+)[‑-](\d+)", m.group(1) or m.group(2), re.IGNORECASE):
                hit = evidence[int(n) - 1] if 0 < int(n) <= len(evidence) else None
                if hit and hit.url and hit.source_type.lower() == kind.lower() and hit.url not in {u for _, u in found}:
                    found.append(((urlparse(hit.url).hostname or "source").removeprefix("www."), hit.url))
            return " (" + ", ".join(f"[{name}]({url})" for name, url in found) + ")" if found else ""

        return cls._CITED_IDS.sub(links, text or "").strip() if text else text

    def _format_evidence(self, hits: list[EvidenceHit]) -> str:
        if not hits:
            return "(no evidence retrieved - mark gaps accordingly)"
        lines = []
        for i, h in enumerate(hits, 1):
            label = f"{h.source_type}-{i}"
            header = f"[{label}] angle={h.angle_key} | query={h.query}"
            if h.title:
                header += f" | title={h.title}"
            if h.url:
                header += f" | url={h.url}"
            lines.append(f"{header}\n{h.text}")
        return "\n\n".join(lines)

    def _llm_json(self, prompt: str, *, temperature: float,
                  max_tokens: int = 3800) -> dict[str, Any]:
        try:
            # Bigger budget so structured JSON isn't truncated mid-string. Measured live:
            # 2200 truncated mid-JSON on a 19-evidence-hit synthesis (finish_reason=length),
            # which _loads_lenient couldn't salvage - the caller got back {} and published
            # a report with a real "ready" message but every section empty, no error shown
            # anywhere. Callers that ask for many fields at once raise it further still.
            resp = llm([{"role": "user", "content": prompt}], None, temperature,
                       max_tokens=max_tokens)
            text = (resp.choices[0].message.content or "").strip()
            text = text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            parsed = self._loads_lenient(text)
            return parsed if isinstance(parsed, dict) else {}
        except Exception as e:
            log.warning(f"LLM JSON parse failed: {e}")
            return {}

    @staticmethod
    def _loads_lenient(text: str) -> Any:
        """Parse JSON; if it's truncated/garbled, salvage the largest valid object."""
        import re as _re
        try:
            return json.loads(text)
        except Exception:
            pass
        # grab from first '{' to last '}' and retry
        s, e = text.find("{"), text.rfind("}")
        if s != -1 and e > s:
            chunk = text[s:e + 1]
            try:
                return json.loads(chunk)
            except Exception:
                # drop a trailing unterminated string/array and close braces
                chunk = _re.sub(r",\s*\"[^\"]*$", "", chunk)
                chunk = chunk.rsplit(",", 1)[0]
                for closer in ("}", "]}", "}}"):
                    try:
                        return json.loads(chunk + closer)
                    except Exception:
                        continue
        return {}
