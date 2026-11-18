"""
Persists research executor output as downloadable artifacts (markdown report, JSON, CSV).
"""

from __future__ import annotations

import csv
import html as html_mod
import json
import re
import uuid
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from app.agents.marketing.schemas import (
    ComparisonMatrixReport,
    CompetitorDossierReport,
    ClaimVerdictReport,
    ResearchBriefReport,
    Finding,
    SourceRef,
)
from app.core.logger import get_logger

log = get_logger(__name__)

_STORAGE_ROOT = Path(__file__).resolve().parents[2] / "storage" / "research"
_READ_MAX_CHARS = 24000
_READ_MAX_SOURCE_CHARS = 1000000


class _ReadableHTML(HTMLParser):
    """Bounded visible text, including complete multiline cells within the budget."""
    _ignored = frozenset({"head", "script", "style"})
    _breaks = frozenset({"br", "p", "div", "tr", "td", "th", "li", "section", "table",
                         "h1", "h2", "h3", "h4", "h5", "h6"})

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.remaining = _READ_MAX_CHARS
        self.ignored_depth = 0
        self.truncated = False

    def handle_starttag(self, tag, attrs):
        if tag in self._ignored:
            self.ignored_depth += 1
        elif not self.ignored_depth and tag in self._breaks:
            self.handle_data("\n")

    def handle_endtag(self, tag):
        if tag in self._ignored:
            self.ignored_depth = max(0, self.ignored_depth - 1)
        elif not self.ignored_depth and tag in self._breaks:
            self.handle_data("\n")

    def handle_data(self, data):
        if self.ignored_depth or not data:
            return
        if len(data) > self.remaining:
            self.truncated = True
        if self.remaining:
            self.parts.append(data[:self.remaining])
            self.remaining -= min(len(data), self.remaining)

    def text(self):
        text = re.sub(r"[ \t]+", " ", "".join(self.parts))
        text = re.sub(r" *\n *", "\n", text)
        return re.sub(r"\n{3,}", "\n\n", text).strip()


def _slug(text: str, fallback: str = "table") -> str:
    """Filename stem from a human title. Several agents each export a table in one
    run, so a fixed name left the user staring at eight identical 'table.csv' rows
    with no way to tell which was which."""
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:60].rstrip("-") or fallback


def _rows_as_points(rows: list[list], limit: int = 4) -> list[str]:
    """A few table rows rendered as plain lines for the chat hand-back.

    Verbatim from the table - no summarising, because a re-narrated deliverable is where
    invented figures have crept in before. Rows whose first cell is a label ("Grammar
    Issues", "Fix (high)") read naturally as "label: value"; wider rows are joined with a
    separator so a lead or entity row still reads as one line.
    """
    import html as _html
    out: list[str] = []
    for row in (rows or []):
        # Page titles are captured from HTML, so they arrive entity-escaped. Chat is not
        # HTML - left as-is the founder reads "SEO Marketing &amp; Optimization".
        cells = [" ".join(_html.unescape(str(c)).split())
                 for c in (row or []) if str(c or "").strip()]
        if not cells:
            continue
        if len(cells) == 2:
            line = f"{cells[0]}: {cells[1]}"
        else:
            line = " · ".join(cells[:4])
        out.append(line[:180])
        if len(out) >= limit:
            break
    return out


class ResearchDeliverableService:
    """Write structured reports to disk; return manifest for agent/UI consumption."""

    def publish(
        self,
        company_id: str,
        *,
        department_id: str | None,
        agent_role: str,
        report_type: str,
        title: str,
        report: Any,
        evidence_count: int = 0,
    ) -> dict:
        # What changed since the last dossier on this competitor. Computed BEFORE this run is
        # written to disk, or it would diff against itself. Failure here must never cost the
        # report, so it is best-effort.
        if report_type == "competitor_dossier" and hasattr(report, "alerts"):
            try:
                prev = self.previous_dossier(company_id, getattr(report, "competitor", "") or "")
                changes = self.diff_dossiers(prev, report)
                if changes:
                    from app.agents.marketing.schemas import Alert
                    report.alerts = [Alert.model_validate(c) for c in changes]
            except Exception as exc:
                log.warning(f"dossier diff failed: {exc}")

        report_id = str(uuid.uuid4())
        base = _STORAGE_ROOT / company_id / report_id
        base.mkdir(parents=True, exist_ok=True)

        files: list[dict] = []

        md_path = base / "report.md"
        md_path.write_text(self._to_markdown(report_type, title, report), encoding="utf-8")
        files.append(self._file_entry(md_path, "markdown", "report.md"))

        json_path = base / "data.json"
        payload = report.model_dump() if hasattr(report, "model_dump") else report
        json_path.write_text(
            json.dumps(
                {
                    "report_type": report_type,
                    "title": title,
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "agent_role": agent_role,
                    "evidence_count": evidence_count,
                    "report": payload,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        files.append(self._file_entry(json_path, "json", "data.json"))

        # One styled .xlsx per table - no parallel .csv duplicate. CSV is written only if
        # the xlsx write fails, so there is always exactly one spreadsheet artifact.
        if report_type == "comparison_matrix" and isinstance(report, ComparisonMatrixReport):
            xlsx_path = base / "comparison.xlsx"
            try:
                self._write_xlsx(
                    xlsx_path,
                    ["option", "best_for", "pros", "cons", "evidence_strength", "notes"],
                    [[r.option, r.best_for, "; ".join(r.pros), "; ".join(r.cons),
                      r.evidence_strength.value, r.notes] for r in report.rows],
                    sheet_title=title,
                )
                files.append(self._file_entry(xlsx_path, "xlsx", "comparison.xlsx"))
            except Exception as exc:
                log.warning(f"comparison XLSX write failed, falling back to CSV: {exc}")
                csv_path = base / "comparison.csv"
                self._write_comparison_csv(csv_path, report)
                files.append(self._file_entry(csv_path, "csv", "comparison.csv"))

        if report_type in ("research_brief", "competitor_dossier"):
            findings = getattr(report, "findings", None) or []
            xlsx_path = base / "findings.xlsx"
            try:
                self._write_xlsx(
                    xlsx_path, ["headline", "detail", "confidence", "implications"],
                    [[f.headline, f.detail, f.confidence.value, f.implications] for f in findings],
                    sheet_title="Findings",
                )
                files.append(self._file_entry(xlsx_path, "xlsx", "findings.xlsx"))
            except Exception as exc:
                log.warning(f"findings XLSX write failed, falling back to CSV: {exc}")
                findings_csv = base / "findings.csv"
                self._write_findings_csv(findings_csv, report)
                files.append(self._file_entry(findings_csv, "csv", "findings.csv"))

        # Colourful HTML deliverable - the primary chip the user opens, same renderer
        # every other agent's report uses. Markdown/JSON/Excel above stay on disk as
        # the plain-text/export path; this never blocks them if rendering fails.
        html_name = None
        try:
            spec = self._report_to_spec(report_type, title, report)
            from app.services.analytics.report_renderer import render_dossier_html
            html_body = render_dossier_html(spec)
            html_name = f"{_slug(title, 'report')}.html"
            html_path = base / html_name
            html_path.write_text(self._clean_text(html_body), encoding="utf-8")
            files.insert(0, self._file_entry(html_path, "html", html_name))
        except Exception as exc:
            log.warning(f"research HTML report render failed [{report_type}]: {exc}")
            html_name = None

        manifest = {
            "report_id": report_id,
            "title": title,
            "report_type": report_type,
            "department_id": department_id,
            "files": files,
            "primary_markdown": str(md_path),
            # A few headline lines, copied VERBATIM out of the already-validated structured
            # report, so the chat hand-back can show what the report actually says instead of
            # only "your report is ready". Deliberately not LLM-written: re-narrating a
            # finished report is exactly where fabricated numbers and mislabelled subjects
            # came from before, so this is a straight copy of text that already passed schema
            # validation, or nothing at all.
            "summary_points": self._summary_points(report_type, report),
        }
        if html_name:
            manifest["primary_html"] = html_name
        (base / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        log.info(f"Research deliverable published: {report_id} ({report_type})")
        return manifest

    @staticmethod
    def _summary_points(report_type: str, report: Any) -> list[str]:
        """Up to 4 headline lines lifted verbatim from the structured report. Never
        generated text - only fields the schema already validated."""
        def _clean(v: Any) -> str:
            return " ".join(str(v or "").split())[:180]

        pts: list[str] = []
        try:
            if report_type == "claim_verdict":
                verdict = getattr(getattr(report, "verdict", None), "value", None)
                if verdict:
                    cite = "safe to cite" if getattr(report, "safe_to_cite", False) else "not safe to cite"
                    pts.append(f"Verdict: {verdict} ({cite})")
                if getattr(report, "summary", ""):
                    pts.append(_clean(report.summary))
                return [p for p in pts if p][:4]

            # A dossier's key_takeaways ARE the hand-back - they are the "so what" the founder
            # wants in chat, and they beat any headline we could pick for them.
            for line in (getattr(report, "key_takeaways", None) or []):
                if _clean(line):
                    pts.append(_clean(line))
            for line in (getattr(report, "executive_summary", None) or []):
                if _clean(line):
                    pts.append(_clean(line))
            if not pts:
                # Dossiers have no executive_summary - use the first real findings-shaped
                # entries from whichever sections actually got filled.
                for field in ("findings", "overview", "firmographics", "positioning",
                              "products", "pricing_signals", "recent_moves"):
                    for item in (getattr(report, field, None) or []):
                        head = _clean(getattr(item, "headline", "") or item)
                        if head:
                            pts.append(head)
                    if len(pts) >= 4:
                        break
        except Exception as exc:
            log.warning(f"summary_points extraction failed [{report_type}]: {exc}")
            return []
        return pts[:4]

    # ── Formatters ────────────────────────────────────────────────────────────

    def _to_markdown(self, report_type: str, title: str, report: Any) -> str:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        lines = [f"# {title}", "", f"*Generated: {ts} | Type: {report_type}*", ""]

        if isinstance(report, ResearchBriefReport):
            lines += ["## Executive Summary", ""]
            lines += [f"- {b}" for b in report.executive_summary] or ["- (none)"]
            lines += ["", "## Findings", ""]
            for i, f in enumerate(report.findings, 1):
                lines += [
                    f"### {i}. {f.headline} *(confidence: {f.confidence.value})*",
                    "",
                    f.detail,
                    "",
                ]
                if f.implications:
                    lines += [f"**Implications:** {f.implications}", ""]
            if report.gaps:
                lines += ["## Gaps / Unverified", ""] + [f"- {g}" for g in report.gaps] + [""]
            if report.recommended_actions:
                lines += ["## Recommended Actions", ""] + [f"- {a}" for a in report.recommended_actions]

        elif isinstance(report, CompetitorDossierReport):
            lines += [f"## Competitor: {report.competitor}", ""]
            if report.key_takeaways:
                lines += ["### Key takeaways", ""] + [f"- {t}" for t in report.key_takeaways] + [""]
            for heading, findings in (
                ("Overview", report.overview),
                ("Company metrics", report.firmographics),
                ("Positioning", report.positioning),
                ("Products & Features", report.products),
                ("Pricing signals", report.pricing_signals),
                ("Audience", report.audience),
                ("Recent moves", report.recent_moves),
                ("Strengths", report.strengths),
                ("Weaknesses", report.weaknesses),
                ("Opportunities", report.opportunities),
                ("Threats", report.threats),
                ("Moat", report.moat),
            ):
                lines += [f"### {heading}", ""]
                lines += self._finding_md(findings) if findings else ["- (none)", ""]
            if report.scores:
                lines += ["### Scorecard", "", "*Our assessment, not a measured metric.*", "",
                          "| Dimension | Score | Basis |", "|---|---|---|"]
                lines += [f"| {s.dimension} | {s.score:g}/10 | {s.rationale} |" for s in report.scores]
                lines.append("")
            if report.comparison:
                others = []
                for r in report.comparison:
                    for o in r.others:
                        name = str(o).split(":")[0].strip()
                        if name and name not in others:
                            others.append(name)
                lines += ["### Head-to-head", "",
                          "| Capability | Us | " + report.competitor + " | "
                          + " | ".join(others) + " |" if others else
                          f"| Capability | Us | {report.competitor} |"]
                lines.append("|---|---|---|" + "---|" * len(others))
                for r in report.comparison:
                    omap = {str(o).split(":")[0].strip():
                            (str(o).split(":", 1)[1].strip() if ":" in str(o) else "")
                            for o in r.others}
                    extra = "".join(f" {omap.get(n, '')} |" for n in others)
                    lines.append(f"| {r.feature} | {r.us or '-'} | {r.competitor or '-'} |{extra}")
                lines.append("")
            if report.timeline:
                lines += ["### Trajectory", ""]
                for t in report.timeline:
                    src = ", ".join(f"[{s.label or s.url}]({s.url})" for s in t.sources if s.url)
                    lines.append(f"- **{t.period}** - {t.event}"
                                 + (f": {t.detail}" if t.detail else "")
                                 + (f" ({src})" if src else ""))
                lines.append("")
            if report.alerts:
                lines += [f"### Changes since the last dossier ({len(report.alerts)})", ""]
                for a in report.alerts:
                    lines.append(f"- **[{a.kind}]** {a.section}: {a.headline}"
                                 + (f" - {a.detail}" if a.detail else ""))
                lines.append("")
            lines += ["### Channels", "", "- " + (", ".join(report.channels) or "(none)"), ""]
            lines += ["### Where we can win", ""] + [f"- {c}" for c in report.counter_moves] + [""]
            if report.action_plan:
                lines += ["### Recommended strategy (next 90 days)", ""]
                for a in report.action_plan:
                    lines.append(f"- **{a.horizon or 'Later'}** - {a.action}"
                                 + (f" ({a.rationale})" if a.rationale else ""))
            if report.findings:
                lines += ["", "### Additional findings", ""]
                lines += self._finding_md(report.findings)

        elif isinstance(report, ClaimVerdictReport):
            lines += [
                f"## Claim",
                "",
                report.claim,
                "",
                f"**Verdict:** `{report.verdict.value}`",
                f"**Safe to cite:** {'Yes' if report.safe_to_cite else 'No'}",
                "",
                f"## Summary",
                "",
                report.summary,
                "",
            ]
            if report.caveats:
                lines += ["## Caveats", ""] + [f"- {c}" for c in report.caveats] + [""]
            if report.supporting_evidence:
                lines += ["## Supporting evidence", ""]
                for s in report.supporting_evidence:
                    lines.append(f"- [{s.confidence.value}] {s.excerpt}")
            if report.contradicting_evidence:
                lines += ["", "## Contradicting evidence", ""]
                for s in report.contradicting_evidence:
                    lines.append(f"- {s.excerpt}")

        elif isinstance(report, ComparisonMatrixReport):
            lines += [f"## Criteria", "", ", ".join(report.criteria) or "-", "", "## Comparison", ""]
            # The pros and cons are the findings: a table of option, best-for, evidence and notes
            # alone showed a founder five rows of "Evidence drawn from the annual report".
            lines += [
                "| Option | Best for | What it stands on | Gaps | Evidence | Notes |",
                "|--------|----------|-------------------|------|----------|-------|",
            ]
            for row in report.rows:
                cells = [row.option, row.best_for, "; ".join(row.pros), "; ".join(row.cons),
                         row.evidence_strength.value, row.notes]
                lines.append("| " + " | ".join(" ".join(str(c or "").replace("|", "/").split())
                                               for c in cells) + " |")
            if report.recommendation:
                lines += ["", "## Recommendation", "", report.recommendation]

        return "\n".join(lines) + "\n"

    @staticmethod
    def _finding_md(findings: list[Finding]) -> list[str]:
        """A Finding as markdown: headline + confidence, detail, source links, why we
        believe it, and any conflicting source - the same evidence trail the HTML
        report shows, in plain text."""
        lines: list[str] = []
        for f in findings:
            lines.append(f"- **{f.headline}** *(confidence: {f.confidence.value})*")
            if f.detail:
                lines.append(f"  {f.detail}")
            for s in f.sources:
                origin = f" _{s.origin.value}_" if s.origin else ""
                link = f"[{s.label}]({s.url})" if s.url else s.label
                lines.append(f"  - Source: {link}{origin}")
            if f.why_we_believe:
                lines.append(f"  - Why we believe this: {f.why_we_believe}")
            if f.implications:
                lines.append(f"  - Implications: {f.implications}")
            if f.conflicting_sources or f.conflict_note:
                conflict_links = ", ".join(
                    (f"[{s.label}]({s.url})" if s.url else s.label) for s in f.conflicting_sources
                )
                note = f" - {f.conflict_note}" if f.conflict_note else ""
                lines.append(f"  - ⚠ Conflicting source(s){(': ' + conflict_links) if conflict_links else ''}{note}")
            lines.append("")
        return lines

    # ── HTML report spec (colourful, sourced deliverable) ───────────────────────

    @staticmethod
    def _source_item(s: SourceRef) -> dict:
        """A SourceRef as the pill the renderer turns into a clickable, origin-badged link.

        `excerpt` is carried too: it is the verbatim span that actually states the claim, and
        the renderer shows it in a collapsed evidence panel. Dropping it here left every claim
        with a link but no quote - a citation the reader still has to go and verify by hand."""
        return {"label": s.label, "url": s.url, "origin": s.origin.value, "excerpt": s.excerpt}

    @classmethod
    def _finding_item(cls, f: Finding) -> dict:
        return {
            "label": f.headline,
            "detail": f.detail,
            "confidence": f.confidence.value,
            "sources": [cls._source_item(s) for s in f.sources],
            "why": f.why_we_believe,
            "implication": f.implications,
            "conflicts": [cls._source_item(s) for s in f.conflicting_sources],
            "conflict_note": f.conflict_note,
        }

    # Sections worth alerting on. A change in what they SELL, CHARGE or SHIP is news; a
    # reworded positioning line or a new inferred strength is not, so assessments are excluded.
    _ALERT_SECTIONS = (
        ("pricing_signals", "Pricing"), ("products", "Product"),
        ("recent_moves", "Moves"), ("firmographics", "Company"),
    )

    def previous_dossier(self, company_id: str, competitor: str) -> dict | None:
        """The most recent published dossier on this same competitor, if any.

        Read straight off the deliverables shelf rather than from memory: the stored
        data.json is the validated report, so a diff against it is verifiable."""
        root = _STORAGE_ROOT / company_id
        if not root.is_dir() or not competitor.strip():
            return None
        want = competitor.strip().lower()
        best: tuple[float, dict] | None = None
        for d in root.iterdir():
            path = d / "data.json"
            if not d.is_dir() or not path.is_file():
                continue
            try:
                blob = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if blob.get("report_type") != "competitor_dossier":
                continue
            rep = blob.get("report") or {}
            if str(rep.get("competitor") or "").strip().lower() != want:
                continue
            ts = d.stat().st_mtime
            if best is None or ts > best[0]:
                best = (ts, rep)
        return best[1] if best else None

    @classmethod
    def diff_dossiers(cls, previous: dict | None, current: Any) -> list[dict]:
        """What changed between the last dossier and this one.

        Deliberately computed, never model-written: an "alert" is only worth the name if it is
        verifiably new, and a model asked "what changed?" will happily invent a change. Matched
        on the finding headline, so a genuinely new claim shows up and a reworded one may too -
        a false 'new' is recoverable, a missed pricing change is not."""
        if not previous:
            return []

        def headline_of(item: Any) -> str:
            """Findings arrive as models on the current side and as plain dicts on the stored
            side, so read both the same way."""
            raw = item.get("headline") if isinstance(item, dict) else getattr(item, "headline", "")
            return " ".join(str(raw or "").split())

        alerts: list[dict] = []
        for field, label in cls._ALERT_SECTIONS:
            old_items = previous.get(field) or []
            new_items = getattr(current, field, None) or []
            old = {headline_of(i).lower(): headline_of(i) for i in old_items if headline_of(i)}
            new = {headline_of(i).lower(): i for i in new_items if headline_of(i)}

            # A fact whose VALUE moved is the only thing here that is certainly a change at
            # the company: "Starter plan costs $29" becoming "$32" is a price rise, and it
            # is what this diff exists to catch. Matching on the wording with the numbers
            # stripped pairs those two up; everything else is a difference in what the two
            # runs happened to find, which is a weaker claim and is labelled as one.
            old_stems = {cls._value_stem(h): h for h in old.values()}
            paired: set[str] = set()
            for key, item in new.items():
                head = headline_of(item)
                stem = cls._value_stem(head)
                prior = old_stems.get(stem)
                if prior and prior.lower() != key:
                    paired.add(prior.lower())
                    alerts.append({
                        "kind": "changed", "section": label, "headline": head,
                        "detail": f"Was: {prior}",
                        "sources": [cls._source_item(s)
                                    for s in (getattr(item, "sources", None) or [])],
                    })

            for key, item in new.items():
                if key in old or cls._value_stem(headline_of(item)) in old_stems:
                    continue
                alerts.append({
                    "kind": "new", "section": label, "headline": headline_of(item),
                    "detail": (getattr(item, "detail", "") or "")
                              + " (First recorded in this run - it may be genuinely new, or "
                                "simply not covered by the previous run.)",
                    "sources": [cls._source_item(s) for s in (getattr(item, "sources", None) or [])],
                })
            for key, headline in old.items():
                if key not in new and key not in paired:
                    alerts.append({"kind": "removed", "section": label, "headline": headline,
                                    "detail": "Present in the previous dossier, absent now - "
                                              "either it changed or this run did not find it."})
        # Value changes first: they are the verified ones, and the reason to read this list.
        alerts.sort(key=lambda a: {"changed": 0, "removed": 1, "new": 2}.get(a["kind"], 3))
        return alerts[:12]

    @staticmethod
    def _value_stem(headline: str) -> str:
        """A headline with its numbers removed, so two statements of the same fact match.

        "Starter plan costs $29 per month" and "...$32 per month" share a stem, which is how
        a price change is told apart from a fact that merely appeared or vanished between
        runs.
        """
        import re as _re
        stem = _re.sub(r"[\d.,]+", "", (headline or "").lower())
        stem = _re.sub(r"[$£€%]", "", stem)
        return " ".join(stem.split())

    @classmethod
    def _timeline_item(cls, t: Any) -> dict:
        return {
            "period": t.period,
            "event": t.event,
            "detail": t.detail,
            "sources": [cls._source_item(s) for s in t.sources],
        }

    @classmethod
    def _source_as_item(cls, s: SourceRef) -> dict:
        """A standalone SourceRef (e.g. claim_verdict's supporting/contradicting
        evidence lists) shown as its own card, not nested inside a Finding."""
        return {
            "label": s.label,
            "detail": s.excerpt,
            "confidence": s.confidence.value,
            "source": cls._source_item(s),
        }

    @staticmethod
    def _finding_stats(*groups: list[Finding]) -> dict[str, int]:
        """Honest meta-stats about a set of findings for the hero stat strip - counted
        from the actual data, never a guessed/rounded number."""
        all_findings = [f for g in groups for f in g]
        urls: set[str] = set()
        high = conflicts = 0
        for f in all_findings:
            urls.update(s.url for s in f.sources if s.url)
            if f.confidence.value == "high":
                high += 1
            if f.conflicting_sources:
                conflicts += 1
        return {"findings": len(all_findings), "sources": len(urls),
                "high_confidence": high, "conflicts": conflicts}

    def _report_to_spec(self, report_type: str, title: str, report: Any) -> dict:
        """Turn a structured research report into the render_dossier_html spec - the
        colourful, sourced HTML deliverable every research tool now publishes."""
        spec: dict[str, Any] = {"title": title, "footer": "Generated by Agentra · Research"}
        sections: list[dict] = []

        # A fact belongs in one section. The model files the same statement under Overview
        # and again under Positioning - "Search visibility platform powered by a large web
        # crawler" appeared verbatim in both - which pads the count and makes the reader
        # check twice whether they are looking at something new. First section to claim it
        # keeps it; matching is on the exact wording once cased and spaced alike, so only
        # true repeats are dropped and a genuinely reworded finding survives.
        seen_headlines: set[str] = set()
        # Every finding that survives to the page, in render order. The stat strip is
        # counted from THIS rather than from the report's raw fields, so the headline
        # number is by construction the number of findings on the page - the two used to
        # be maintained as separate lists and had already drifted by twelve.
        rendered_findings: list[Finding] = []

        def add_findings(heading: str, icon: str, findings: list[Finding], accent: str):
            fresh = []
            for f in findings or []:
                key = " ".join(str(f.headline or "").split()).lower().rstrip(".")
                if not key or key in seen_headlines:
                    continue
                seen_headlines.add(key)
                fresh.append(f)
            if fresh:
                rendered_findings.extend(fresh)
                sections.append({"heading": heading, "icon": icon, "accent": accent,
                                  "items": [self._finding_item(f) for f in fresh]})

        def add_tags(heading: str, icon: str, items: list[str], accent: str):
            if items:
                sections.append({"heading": heading, "icon": icon, "accent": accent, "tags": items})

        def add_plain(heading: str, icon: str, items: list[str], accent: str):
            if items:
                sections.append({"heading": heading, "icon": icon, "accent": accent,
                                  "items": [{"label": x} for x in items]})

        if isinstance(report, CompetitorDossierReport):
            spec["badge"] = "Competitor Intelligence · Research"
            spec["subtitle"] = f"Competitor dossier · {report.competitor}"
            spec["takeaways"] = list(report.key_takeaways or [])
            spec["alerts"] = [a.model_dump() for a in (report.alerts or [])]
            add_findings("Overview", "🏢", report.overview, "slate")
            add_findings("Company Metrics", "📊", report.firmographics, "blue")
            add_findings("Positioning", "🎯", report.positioning, "violet")
            add_findings("Products & Features", "🛠️", report.products, "blue")
            add_findings("Pricing Signals", "💰", report.pricing_signals, "amber")
            add_findings("Audience", "🧑‍🤝‍🧑", report.audience, "teal")
            add_tags("Channels", "📡", report.channels, "slate")
            if report.scores:
                sections.append({"heading": "Scorecard", "icon": "🏅", "accent": "violet",
                                  "scores": [s.model_dump() for s in report.scores]})
            if report.comparison:
                sections.append({"heading": "Head-to-Head", "icon": "⚔️", "accent": "blue",
                                  "competitor": report.competitor,
                                  "comparison": [c.model_dump() for c in report.comparison]})
            if report.timeline:
                sections.append({"heading": "Trajectory", "icon": "🗓️", "accent": "teal",
                                  "events": [self._timeline_item(t) for t in report.timeline]})
            add_findings("Recent Moves", "🚀", report.recent_moves, "blue")
            add_findings("Strengths", "💪", report.strengths, "green")
            add_findings("Weaknesses", "⚠️", report.weaknesses, "red")
            add_findings("Opportunities", "🌱", report.opportunities, "green")
            add_findings("Threats", "🛑", report.threats, "red")
            add_findings("Moat", "🛡️", report.moat, "slate")
            add_tags("Where We Can Win", "♟️", report.counter_moves, "teal")
            if report.action_plan:
                sections.append({"heading": "Recommended Strategy", "icon": "🧭", "accent": "violet",
                                  "note": "Next 90 days against this competitor.",
                                  "actions": [a.model_dump() for a in report.action_plan]})
            add_findings("Additional Findings", "🔎", report.findings, "violet")
            # Counted last, off what actually reached the page.
            st = self._finding_stats(rendered_findings)
            spec["stats"] = [
                {"label": "Findings", "value": st["findings"]},
                {"label": "Sources Cited", "value": st["sources"]},
                {"label": "High Confidence", "value": st["high_confidence"]},
                {"label": "Conflicts Flagged", "value": st["conflicts"]},
            ]

        elif isinstance(report, ResearchBriefReport):
            spec["badge"] = "Research Brief"
            st = self._finding_stats(report.findings)
            spec["stats"] = [
                {"label": "Findings", "value": st["findings"]},
                {"label": "Sources Cited", "value": st["sources"]},
                {"label": "High Confidence", "value": st["high_confidence"]},
                {"label": "Gaps", "value": len(report.gaps)},
            ]
            spec["summary"] = report.executive_summary
            add_findings("Findings", "🔎", report.findings, "violet")
            add_plain("Gaps / Unverified", "❓", report.gaps, "amber")
            add_plain("Recommended Actions", "✅", report.recommended_actions, "green")

        elif isinstance(report, ClaimVerdictReport):
            spec["badge"] = "Claim Verification"
            verdict_accent = {"verified": "green", "unverified": "red",
                               "inconclusive": "amber"}.get(report.verdict.value, "slate")
            spec["stats"] = [
                {"label": "Verdict", "value": report.verdict.value.title()},
                {"label": "Safe to Cite", "value": "Yes" if report.safe_to_cite else "No"},
                {"label": "Supporting", "value": len(report.supporting_evidence)},
                {"label": "Contradicting", "value": len(report.contradicting_evidence)},
            ]
            spec["summary"] = [report.summary] if report.summary else []
            sections.append({
                "heading": f"Verdict: {report.verdict.value}", "icon": "⚖️", "accent": verdict_accent,
                "note": "Safe to cite." if report.safe_to_cite else "Not safe to cite yet.",
                "items": ([{"label": "Why we believe this", "detail": report.why_we_believe}]
                          if report.why_we_believe else []),
            })
            if report.supporting_evidence:
                sections.append({"heading": "Supporting Evidence", "icon": "👍", "accent": "green",
                                  "items": [self._source_as_item(s) for s in report.supporting_evidence]})
            if report.contradicting_evidence:
                sections.append({"heading": "Contradicting Evidence", "icon": "👎", "accent": "red",
                                  "items": [self._source_as_item(s) for s in report.contradicting_evidence]})
            add_plain("Caveats", "⚠️", report.caveats, "amber")

        elif isinstance(report, ComparisonMatrixReport):
            spec["badge"] = "Comparison"
            st = self._finding_stats(report.findings)
            spec["stats"] = [
                {"label": "Options Compared", "value": len(report.rows)},
                {"label": "Criteria", "value": len(report.criteria)},
                {"label": "Findings", "value": st["findings"]},
                {"label": "Sources Cited", "value": st["sources"]},
            ]
            if report.rows:
                sections.append({
                    "heading": "Comparison", "icon": "📊", "accent": "violet",
                    "table": {
                        "headers": ["Option", "Best for", "What it stands on", "Gaps", "Evidence",
                                    "Notes"],
                        "rows": [[r.option, r.best_for, "; ".join(r.pros), "; ".join(r.cons),
                                  r.evidence_strength.value, r.notes] for r in report.rows],
                    },
                })
            add_findings("Findings", "🔎", report.findings, "violet")
            if report.recommendation:
                spec["summary"] = [report.recommendation]

        spec["sections"] = sections
        return spec

    def _write_comparison_csv(self, path: Path, report: ComparisonMatrixReport) -> None:
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["option", "best_for", "pros", "cons", "evidence_strength", "notes"])
            for row in report.rows:
                writer.writerow([
                    row.option,
                    row.best_for,
                    "; ".join(row.pros),
                    "; ".join(row.cons),
                    row.evidence_strength.value,
                    row.notes,
                ])

    def _write_findings_csv(self, path: Path, report: Any) -> None:
        findings = getattr(report, "findings", None) or []
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["headline", "detail", "confidence", "implications"])
            for item in findings:
                writer.writerow([
                    item.headline,
                    item.detail,
                    item.confidence.value,
                    item.implications,
                ])

    # ── Excel + standalone tables ─────────────────────────────────────────────

    # Colour scheme for the auto-formatted report. The report is the CEO-facing artefact,
    # so a table is styled like an agency deliverable, not dumped as a grid: a title bar,
    # a filled header, section bands, and rows tinted by their own verdict.
    _FILL = {
        "title":  "1F3864",   # deep blue title bar
        "header": "2E5496",   # header row
        "section": "FFF2CC",  # section band (grouped rows)
        "green":  "C6EFCE", "blue": "BDD7EE", "yellow": "FFEB9C", "red": "F8CBAD",
    }

    @classmethod
    def _row_tone(cls, cells: list) -> str | None:
        """Which verdict-colour, if any, a row carries - read from its own cells so the
        colour reflects the data, not a guess. Checks most-urgent first. Explicit '(green)'
        style markers win; then tier / severity / status words our tools actually emit."""
        blob = " ".join(str(c or "").lower() for c in cells)
        if "(red)" in blob or "(green)" in blob or "(blue)" in blob:
            return "red" if "(red)" in blob else "green" if "(green)" in blob else "blue"
        import re as _re
        def has(*words):
            return any(_re.search(r"(?<![a-z])" + w + r"(?![a-z])", blob) for w in words)
        if has("competitive", "critical", "high", "fail", "failed", "issue", "missing",
               "violation", "overdue", "behind", "blocked") or "not connected" in blob or "at risk" in blob:
            return "red"
        if has("recommended", "pass", "passed", "ok", "present", "clean", "compliant",
               "verified", "live", "strong") or "on track" in blob:
            return "green"
        if has("moderate", "consider", "developing"):
            return "blue"
        if has("medium", "warning", "warn", "stiff", "flat", "thin", "weak") or "needs review" in blob:
            return "yellow"
        return None

    @classmethod
    def _write_xlsx(cls, path: Path, headers: list[str], rows: list[list], sheet_title: str = "Data") -> None:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        import re as _re
        wb = Workbook()
        ws = wb.active
        safe = _re.sub(r"[:\\/?*\[\]]", " ", sheet_title or "Data").strip() or "Data"
        ws.title = safe[:31]
        ncols = max(1, len(headers))
        thin = Side(style="thin", color="D9D9D9")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)

        def fill(hexcolor):
            return PatternFill("solid", fgColor=hexcolor)

        # 1) Title bar across all columns.
        ws.append([str(sheet_title or "Report")] + [""] * (ncols - 1))
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
        tc = ws.cell(row=1, column=1)
        tc.font = Font(bold=True, size=13, color="FFFFFF")
        tc.fill = fill(cls._FILL["title"])
        tc.alignment = Alignment(vertical="center", horizontal="left")
        ws.row_dimensions[1].height = 24

        # 2) Header row.
        ws.append([str(h) for h in headers])
        for cell in ws[2]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = fill(cls._FILL["header"])
            cell.border = border
            cell.alignment = Alignment(vertical="center")

        # 3) Data rows - section bands where only the first cell is filled, else tint by verdict.
        used_tones = set()
        for row in rows:
            vals = ["" if v is None else str(v) for v in row]
            ws.append(vals)
            r = ws.max_row
            is_section = bool(vals and vals[0].strip()) and all(not v.strip() for v in vals[1:])
            if is_section:
                ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncols)
                c = ws.cell(row=r, column=1)
                c.font = Font(bold=True, color="7F6000")
                c.fill = fill(cls._FILL["section"])
            else:
                tone = cls._row_tone(vals)
                for i in range(1, ncols + 1):
                    cell = ws.cell(row=r, column=i)
                    cell.border = border
                    if tone:
                        cell.fill = fill(cls._FILL[tone])
                if tone:
                    used_tones.add(tone)

        # 4) Legend for whatever colours actually appeared - so the CEO can read them.
        if used_tones:
            ws.append([""] * ncols)
            legend = {"green": "Recommended / good", "blue": "Moderate / consider",
                      "yellow": "Needs attention", "red": "Competitive / issue"}
            for tone in ("green", "blue", "yellow", "red"):
                if tone in used_tones:
                    ws.append([legend[tone]] + [""] * (ncols - 1))
                    ws.cell(row=ws.max_row, column=1).fill = fill(cls._FILL[tone])

        ws.freeze_panes = "A3"
        for col in ws.columns:
            letter = None
            for c in col:
                if getattr(c, "column_letter", None):
                    letter = c.column_letter
                    break
            if not letter:
                continue
            width = min(max((len(str(c.value or "")) for c in col), default=10) + 2, 70)
            ws.column_dimensions[letter].width = width
        wb.save(path)

    # Look-alike characters models reach for that behave differently from the plain ones.
    # A non-breaking hyphen renders identically to a hyphen but is a different codepoint,
    # so a reader searching the published page for "cost-per-acquisition" finds nothing,
    # and CMSes and spellcheckers treat the word as unknown. Zero-width characters are
    # worse for being invisible: they survive every copy-paste and corrupt slugs, anchors
    # and diffs with no visible cause. Normalised at the point of writing, because this is
    # the file a human is going to publish.
    _CHAR_FIXES = {
        "‑": "-",        # non-breaking hyphen  -> hyphen-minus
        "‐": "-",        # unicode hyphen       -> hyphen-minus
        " ": " ",        # non-breaking space   -> space
        "​": "",         # zero-width space     -> gone
        "‌": "",         # zero-width non-joiner
        "‍": "",         # zero-width joiner
        "﻿": "",         # byte-order mark
    }

    @classmethod
    def _clean_text(cls, text: str) -> str:
        """Replace invisible and look-alike characters with their plain equivalents.

        Deliberately narrow: em dashes, curly quotes and accented letters are left
        alone. Those are real typography a writer may have meant. Only characters that
        LOOK like something they are not are touched.
        """
        for bad, good in cls._CHAR_FIXES.items():
            if bad in text:
                text = text.replace(bad, good)
        return text

    def write_doc(
        self,
        company_id: str,
        *,
        agent_role: str,
        title: str,
        markdown: str,
        department_id: str | None = None,
        report_id: str | None = None,
    ) -> dict:
        """Publish a prose document (e.g. a humanised blog post) as a .md file."""
        # Durable background jobs reuse their UUID when retrying file registration.
        # Validate caller-supplied IDs before using them in a filesystem path.
        report_id = str(uuid.UUID(report_id)) if report_id else str(uuid.uuid4())
        base = _STORAGE_ROOT / company_id / report_id
        base.mkdir(parents=True, exist_ok=True)
        # Named after the piece, like every other export here. Every document was
        # "content.md", so a five-article series arrived as five identical chips.
        name = f"{_slug(title, 'document')}.md"
        md_path = base / name
        # The piece's own headline is kept; the title is added only when it has none.
        # Prepending it always printed the headline twice at the top of every article
        # that already opened with its H1.
        body = (markdown or "").lstrip()
        text = body if body.startswith("#") else f"# {title}\n\n{body}"
        md_path.write_text(self._clean_text(f"{text}\n"), encoding="utf-8")
        files = [self._file_entry(md_path, "markdown", name)]
        manifest = {"report_id": report_id, "title": title, "report_type": "document",
                    "department_id": department_id, "files": files}
        (base / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        log.info(f"Content doc published: {report_id}")
        return manifest

    def write_table(
        self,
        company_id: str,
        *,
        agent_role: str,
        title: str,
        headers: list[str],
        rows: list[list],
        department_id: str | None = None,
    ) -> dict:
        """Publish an arbitrary table as Excel + HTML (used by SWOT, pricing, leads…).

        Founders open the HTML chip in chat; Excel is the downloadable spreadsheet.
        CSV is only a fallback when xlsx write fails.
        """
        report_id = str(uuid.uuid4())
        base = _STORAGE_ROOT / company_id / report_id
        base.mkdir(parents=True, exist_ok=True)
        files: list[dict] = []

        stem = _slug(title)

        # ONE spreadsheet per table. Styled .xlsx is the download; CSV only if xlsx fails.
        xlsx_ok = False
        xlsx_path = base / f"{stem}.xlsx"
        try:
            self._write_xlsx(xlsx_path, headers, rows, sheet_title=title)
            files.append(self._file_entry(xlsx_path, "xlsx", xlsx_path.name))
            xlsx_ok = True
        except Exception as exc:
            log.warning(f"XLSX write failed: {exc}")

        if not xlsx_ok:
            csv_path = base / f"{stem}.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(headers)
                w.writerows(rows)
            files.append(self._file_entry(csv_path, "csv", csv_path.name))

        # HTML companion — same surface as dossiers/briefs, so SWOT/pricing/etc. are not
        # Excel-only while competitor dossiers look polished.
        html_name = None
        try:
            from app.services.analytics.report_renderer import render_report_html
            safe_headers = [str(h) for h in headers]
            safe_rows = [[str(c) if c is not None else "" for c in row] for row in rows]
            spec = {
                "title": title,
                "badge": "Research",
                "footer": "Generated by Agentra · Research",
                "stats": [
                    {"label": "Rows", "value": len(rows)},
                    {"label": "Columns", "value": len(headers)},
                ],
                "sections": [{
                    "heading": title,
                    "icon": "📊",
                    "accent": "blue",
                    "table": {"headers": safe_headers, "rows": safe_rows},
                }],
            }
            html_name = f"{stem}.html"
            html_path = base / html_name
            html_path.write_text(self._clean_text(render_report_html(spec)), encoding="utf-8")
            files.insert(0, self._file_entry(html_path, "html", html_name))
        except Exception as exc:
            log.warning(f"table HTML write failed: {exc}")
            html_name = None

        manifest = {
            "report_id": report_id, "title": title, "report_type": "table",
            "department_id": department_id, "files": files, "rows": len(rows),
            # Without this a table deliverable hands back only its own filename, so the
            # chat reads "here's what came back:" followed by nothing - and the closing
            # line "every line above is copied from the report" points at no lines at all.
            # These are the report's own first rows, verbatim, so the founder learns
            # something without opening the file and without anything being re-narrated.
            "summary_points": _rows_as_points(rows),
        }
        if html_name:
            manifest["primary_html"] = html_name
        (base / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        log.info(f"Table deliverable published: {report_id} ({len(rows)} rows)")
        return manifest

    def write_report(
        self,
        company_id: str,
        *,
        agent_role: str,
        title: str,
        spec: dict,
        department_id: str | None = None,
        report_id: str | None = None,
        extra: dict | None = None,
        sidecar: dict | None = None,
    ) -> dict:
        """Publish a rich, styled HTML report (the agency-deliverable surface) plus its
        raw JSON. `spec` is the structured report (see report_renderer). Every agent can
        call this - one renderer, so every report looks like one product.

        `extra` keys are merged onto the manifest (e.g. seo_preview, report_variant).
        `sidecar` is written as sidecar.json for follow-up tools (e.g. deep dive payload).
        Pass `report_id` to publish a second HTML into an existing audit folder."""
        from app.services.analytics.report_renderer import render_report_html
        report_id = report_id or str(uuid.uuid4())
        base = _STORAGE_ROOT / company_id / report_id
        base.mkdir(parents=True, exist_ok=True)

        # Name the file after the report itself, not a generic "report.html". Two reports
        # produced in the same run (e.g. a Google Analytics report and a Search Console
        # report) both landing as "report.html" read as one merged file to the founder;
        # distinct names make them visibly separate deliverables.
        fname = f"{_slug(title, 'report')}.html"
        html_path = base / fname
        variant = (spec.get("report_variant") or (extra or {}).get("report_variant") or "")
        if str(variant).startswith("seo_"):
            from app.services.seo.seo_report_html import render_seo_monday_html
            html_body = render_seo_monday_html(spec)
        else:
            html_body = render_report_html(spec)
        html_path.write_text(self._clean_text(html_body), encoding="utf-8")
        json_path = base / "data.json"
        payload = {"title": title, "agent_role": agent_role,
                   "generated_at": datetime.now(timezone.utc).isoformat(),
                   "spec": spec}
        if extra:
            payload["extra"] = {k: v for k, v in extra.items()
                                if k in ("report_variant", "seo_preview", "deep_dive_available")}
        json_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8")

        if sidecar:
            (base / "sidecar.json").write_text(
                json.dumps(sidecar, indent=2, ensure_ascii=False), encoding="utf-8")

        # Only the rendered report is surfaced as a deliverable chip; data.json stays on
        # disk (for re-rendering / debugging) but is not shown - a raw-JSON chip next to
        # the report is just noise for the founder.
        files = [self._file_entry(html_path, "html", fname)]
        if extra:
            for f in files:
                for k in ("report_variant", "seo_preview", "deep_dive_available"):
                    if k in extra:
                        f[k] = extra[k]
        manifest = {"report_id": report_id, "title": title, "report_type": "report",
                    "department_id": department_id, "files": files,
                    "primary_html": fname,
                    # The report's headline KPIs, carried on the manifest so a hand-back can
                    # show a REAL at-a-glance line (from the actual data) without any LLM.
                    "summary_stats": [s for s in (spec.get("stats") or [])
                                      if isinstance(s, dict) and s.get("label")][:5]}
        if extra:
            manifest.update(extra)
        (base / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
        log.info(f"HTML report published: {report_id} ({title[:50]})")
        return manifest

    def read_sidecar(self, company_id: str, report_id: str) -> dict | None:
        """Load sidecar.json for a previously published report (e.g. SEO deep-dive payload)."""
        path = _STORAGE_ROOT / company_id / report_id / "sidecar.json"
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            log.warning(f"read_sidecar failed: {e}")
            return None

    def find_latest_seo_sidecar(self, company_id: str, url_hint: str | None = None) -> dict | None:
        """Find the most recent SEO audit sidecar for this company (optionally matching a URL)."""
        root = _STORAGE_ROOT / company_id
        if not root.is_dir():
            return None
        candidates: list[tuple[float, dict]] = []
        hint = (url_hint or "").lower().replace("https://", "").replace("http://", "").rstrip("/")
        for d in root.iterdir():
            if not d.is_dir():
                continue
            side = d / "sidecar.json"
            if not side.is_file():
                continue
            try:
                data = json.loads(side.read_text(encoding="utf-8"))
            except Exception:
                continue
            if data.get("kind") != "seo_audit":
                continue
            host = (data.get("url") or "").lower().replace("https://", "").replace("http://", "").rstrip("/")
            if hint and hint not in host and host not in hint:
                continue
            candidates.append((side.stat().st_mtime, {**data, "report_id": d.name}))
        if not candidates:
            return None
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]
    def write_landing_page(
        self,
        company_id: str,
        *,
        agent_role: str,
        title: str,
        spec: dict,
        department_id: str | None = None,
    ) -> dict:
        """Publish a real, self-contained landing-page PREVIEW - a page the founder can
        open and judge before it goes anywhere near LandingPageRepository/approval and a
        public URL. Same pattern as write_report: one renderer, one visual product."""
        from app.services.content.landing_page_renderer import render_landing_page_html
        page_id = str(uuid.uuid4())
        base = _STORAGE_ROOT / company_id / page_id
        base.mkdir(parents=True, exist_ok=True)

        fname = f"{_slug(title, 'landing-page')}.html"
        html_path = base / fname
        html_path.write_text(self._clean_text(render_landing_page_html(spec)), encoding="utf-8")
        json_path = base / "data.json"
        json_path.write_text(
            json.dumps({"title": title, "agent_role": agent_role,
                        "generated_at": datetime.now(timezone.utc).isoformat(),
                        "spec": spec}, indent=2, ensure_ascii=False),
            encoding="utf-8")

        files = [self._file_entry(html_path, "html", fname)]
        manifest = {"page_id": page_id, "report_id": page_id, "title": title,
                    "report_type": "landing_page", "department_id": department_id,
                    "files": files, "primary_html": fname,
                    "summary_stats": []}
        (base / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        log.info(f"Landing page preview published: {page_id} ({title[:50]})")
        return manifest

    def list_recent(self, company_id: str, limit: int = 25) -> list[dict]:
        """Deliverables already produced, newest first - title, id and date only.

        Deliberately no content and no search: an agent deciding whether the work
        already exists needs to see the shelf, and it can judge titles better than a
        substring match can. It reads the one it wants with `read`.
        """
        base = _STORAGE_ROOT / company_id
        if not base.is_dir():
            return []
        out: list[dict] = []
        try:
            dirs = sorted(base.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        except Exception as e:
            log.warning(f"deliverable list failed: {e}")
            return []
        for d in dirs[: limit * 2]:
            manifest = d / "manifest.json"
            if not manifest.is_file():
                continue
            try:
                m = json.loads(manifest.read_text(encoding="utf-8"))
            except Exception:
                continue
            out.append({
                "report_id": m.get("report_id") or d.name,
                "title": m.get("title"),
                "report_type": m.get("report_type"),
                "created": datetime.fromtimestamp(
                    d.stat().st_mtime, tz=timezone.utc).date().isoformat(),
                "files": [f.get("name") for f in (m.get("files") or [])],
            })
            if len(out) >= limit:
                break
        return out

    def read(self, company_id: str, report_id: str) -> dict | None:
        """Readable artifact text within a bounded budget; summaries are a fallback."""
        # report_id reaches here from a model, so it is untrusted input on a filesystem
        # path - anchor it and confirm the resolved directory is still inside this
        # company's own storage before reading anything.
        base = (_STORAGE_ROOT / company_id).resolve()
        try:
            target = (base / report_id).resolve()
            if not target.is_dir() or base not in target.parents:
                return None
            m = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
        except Exception:
            return None
        def _out(content: str, *, truncated: bool = False) -> dict:
            result = {"report_id": m.get("report_id") or report_id,
                      "title": m.get("title"),
                      "content": content[:_READ_MAX_CHARS]}
            if truncated or len(content) > _READ_MAX_CHARS:
                result["truncated"] = True
            return result

        def _read_file(name: str, limit: int) -> str:
            path = (target / name).resolve()
            if target not in path.parents:
                raise ValueError("Deliverable file is outside its report directory")
            with path.open(encoding="utf-8", errors="replace") as source:
                return source.read(limit + 1)

        # Markdown or CSV is the plain case and stays first.
        for f in (m.get("files") or []):
            name = f.get("name") or ""
            if not name.endswith((".md", ".csv")):
                continue
            try:
                return _out(_read_file(name, _READ_MAX_CHARS))
            except Exception:
                continue

        # A TABLE DELIVERABLE IS NOT AN UNREADABLE ONE. `_publish_table` writes .html and
        # .xlsx and nothing else, so this returned None for every report published that
        # way - which is most of them. What that looked like from the outside: Alex had a
        # specialist produce a brand voice guide, announced the two files by name, and
        # then answered "deliverable not found" when it went to read back the work it had
        # just delivered.
        for f in (m.get("files") or []):
            name = f.get("name") or ""
            if not name.endswith((".html", ".htm")):
                continue
            try:
                raw = _read_file(name, _READ_MAX_SOURCE_CHARS)
                reader = _ReadableHTML()
                reader.feed(raw[:_READ_MAX_SOURCE_CHARS])
                txt = reader.text()
            except Exception:
                continue
            if txt:
                return _out(txt, truncated=reader.truncated or len(raw) > _READ_MAX_SOURCE_CHARS)

        # summary_points are short chat previews. Reading them before the HTML hid
        # most of a long email cell and made completed work look absent to verification.
        points = [str(p) for p in (m.get("summary_points") or []) if str(p).strip()]
        if points:
            head = str(m.get("title") or "").strip()
            body = "\n".join(f"- {p}" for p in points)
            return _out((head + "\n\n" if head else "") + body)
        return None

    def _file_entry(self, path: Path, fmt: str, name: str) -> dict:
        rel = path.relative_to(_STORAGE_ROOT.parent.parent)
        return {
            "name": name,
            "format": fmt,
            "path": str(path),
            "relative_path": str(rel).replace("\\", "/"),
            "size_bytes": path.stat().st_size,
        }
