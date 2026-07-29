"""
Dynamic research engine - plans investigations via LLM, gathers evidence in parallel,
synthesises into validated structured reports. No hardcoded topic→query maps.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any, Callable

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
    _CHUNK_MIN_EVIDENCE = 9

    def investigate(
        self,
        report_type: str,
        intent: str,
        context: dict[str, Any] | None = None,
    ) -> InvestigationResult:
        ctx = context or {}
        plan = self._plan(report_type, intent, ctx)
        evidence = self._gather(plan, intent)
        if report_type in self._CHUNKABLE_TYPES and len(evidence) > self._CHUNK_MIN_EVIDENCE:
            structured, raw = self._synthesise_chunked(plan, evidence)
        else:
            structured, raw = self._synthesise(plan, evidence)
        structured = self._enrich_structured(report_type, structured, plan, evidence)
        report = parse_report(report_type, structured)
        return InvestigationResult(
            plan=plan,
            evidence=evidence,
            report=report,
            report_type=report_type,
            raw_synthesis=raw,
        )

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

        results: dict[str, tuple[dict, dict]] = {}
        with ThreadPoolExecutor(max_workers=min(len(groups), MAX_WORKERS)) as pool:
            futures = {pool.submit(self._synthesise, plan, hits): key for key, hits in groups.items()}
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
                val = (data or {}).get(field_name)
                if val is None:
                    continue
                if isinstance(val, list):
                    merged.setdefault(field_name, [])
                    merged[field_name].extend(v for v in val if v)
                elif not merged.get(field_name):
                    merged[field_name] = val
        return merged, raw_all

    def _plan(self, report_type: str, intent: str, context: dict) -> InvestigationPlan:
        schema_hint = OUTPUT_MODELS[report_type].model_json_schema()
        prompt = (
            "You are a senior research planner. Design an investigation plan as JSON only.\n"
            f"REPORT TYPE: {report_type}\n"
            f"INTENT: {intent}\n"
            f"CONTEXT: {json.dumps(context, ensure_ascii=False)[:1200]}\n"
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
            "live evidence (e.g. a dossier needs separate angles for company overview/funding, "
            "products & features, pricing, and target audience/customers, not just positioning) - "
            "don't collapse the whole report into one or two angles."
        )
        data = self._llm_json(prompt, temperature=GROQ_TEMPERATURE_TOOL)
        angles = []
        for a in (data.get("angles") or [])[:MAX_ANGLES]:
            queries = [str(q).strip() for q in (a.get("queries") or []) if str(q).strip()]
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
        hits: list[EvidenceHit] = []
        jobs: list[tuple[str, str, str, Callable[[], list[EvidenceHit]]]] = []

        for angle in plan.angles:
            for q in angle.queries:
                if plan.report_type == "competitor_dossier" and plan.context.get("trusted_domains"):
                    jobs.append((
                        angle.key, q, "web",
                        lambda query=q, p=plan: self._search_web_competitor(query, p),
                    ))
                else:
                    jobs.append((angle.key, q, "web", lambda query=q, p=plan: self._search_web(query, p)))

        if self._news:
            jobs.append(("industry_news", intent, "news", lambda: self._search_news(7)))

        if self._memory:
            jobs.append(("prior_work", intent, "memory", lambda: self._search_memory(intent)))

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
                        if h.source_type not in ("news", "memory"):
                            h.angle_key = angle_key
                    hits.extend(got)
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
        return self._search_web(query, plan, {"include_domains": []})

    def _hits_from_search_out(self, query: str, out: dict, *, source_type: str) -> list[EvidenceHit]:
        text = out.get("results") or ""
        if not text or text.startswith("No relevant"):
            return []
        return [EvidenceHit(
            angle_key="web",
            query=out.get("query_used") or query,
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
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        evidence_block = self._format_evidence(evidence)
        constraints = "\n".join(f"- {c}" for c in plan.constraints) or (
            "- Never invent exact revenue or statistics not in evidence."
        )
        schema = OUTPUT_MODELS[plan.report_type].model_json_schema()
        prompt = (
            "You are a research analyst producing a structured report from evidence ONLY.\n"
            f"REPORT TYPE: {plan.report_type}\n"
            f"TITLE: {plan.title}\n"
            f"CONSTRAINTS:\n{constraints}\n\n"
            f"EVIDENCE (only source of facts):\n{evidence_block}\n\n"
            f"Return a single JSON object matching this schema:\n{json.dumps(schema)}\n\n"
            "Rules:\n"
            "- Every finding must map to evidence; tag confidence high/medium/low honestly.\n"
            "- If evidence is thin, list gaps - do not fill with training knowledge.\n"
            "- For claim_verdict: safe_to_cite is true ONLY when verdict is verified with strong evidence.\n"
            "- For competitor_dossier: prefer web_official evidence; tag confidence higher when from official domains.\n"
            "- Every SourceRef.url must be copied EXACTLY from a 'Source: <url>' line in the evidence "
            "above - never invent one. If no such line backs the claim, leave url null.\n"
            "- Set SourceRef.origin from the evidence label prefix: 'official' for web_official-N, "
            "'third_party' for web-N/news-N/memory-N, 'inferred' ONLY for your own reasoning not tied "
            "to one excerpt (and then url stays null).\n"
            "- Fill why_we_believe with one honest line on why the claim is trusted, e.g. 'confirmed "
            "independently by 2 official pages' or 'single third-party mention, not corroborated'.\n"
            "- When two sources disagree (different prices, dates, figures), put the disagreeing one(s) "
            "in conflicting_sources with a conflict_note explaining the discrepancy - never silently "
            "pick one.\n"
            "- Some schema fields are OUR OWN JUDGEMENT, not facts to look up - a dossier's "
            "counter_moves is what WE should do about this competitor, and no search result will "
            "ever contain it. Derive those from the evidence you do have (their strengths, "
            "weaknesses, pricing and recent moves) and mark each one origin='inferred' with url "
            "null. Leaving them empty because no source states them outright is wrong - but so is "
            "inventing a FACT this way; inferred is for reasoning, never for numbers.\n"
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
        # report where evidence was empty AND not one finding anywhere cites a source is a
        # failed run, whatever the model padded it with - collapse it to the honest message.
        if has_any_list_content and not evidence:
            cited = 0
            for fname in schema_fields:
                for item in (data.get(fname) or []):
                    if isinstance(item, dict):
                        cited += len(item.get("sources") or [])
            if cited == 0:
                has_any_list_content = False
                for fname in schema_fields:
                    if isinstance(data.get(fname), list):
                        data[fname] = []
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

    def _llm_json(self, prompt: str, *, temperature: float) -> dict[str, Any]:
        try:
            # Bigger budget so structured JSON isn't truncated mid-string. Measured live:
            # 2200 truncated mid-JSON on a 19-evidence-hit synthesis (finish_reason=length),
            # which _loads_lenient couldn't salvage - the caller got back {} and published
            # a report with a real "ready" message but every section empty, no error shown
            # anywhere.
            resp = llm([{"role": "user", "content": prompt}], None, temperature, max_tokens=3800)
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
