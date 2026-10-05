"""
Monday.com-style SEO audit HTML — the file the founder opens via “Open Report”.

Chat only shows a short summary; this renderer is the full colorful deliverable:
10-section deep dive, score ring, category pills, CWV cards, issue cards with Fix +
Impact (+ JSON-LD), checklists/tables, tiered roadmap, and code-fix appendix.
"""

from __future__ import annotations

import html
from typing import Any

from app.services.seo.seo_report_builder import _is_placeholder_evidence


def _e(v: Any) -> str:
    return html.escape("" if v is None else str(v))


def _score_color(v: int) -> str:
    if v >= 90:
        return "#16A34A"
    if v >= 75:
        return "#CA8A04"
    if v >= 60:
        return "#D97706"
    if v >= 40:
        return "#EA580C"
    return "#DC2626"


def _sev_border(sev: str) -> str:
    s = (sev or "").lower()
    if s == "critical":
        return "#DC2626"
    if s == "warning":
        return "#D97706"
    return "#64748B"


def _metric_tone(label: str, value: str) -> tuple[str, str]:
    """Return (status_label, color) from a PSI string like '2.9 s' or '0.18'.

    The unit has to be read, not assumed. PageSpeed reports the same metric either way -
    "0.3 s" here, "Root document took 30 ms" there - and taking the bare number as seconds
    rated a 30 ms server response POOR, which is about as fast as a response gets, and
    would have sent someone optimising the one thing already working.
    """
    import re

    lab = (label or "").upper()
    raw = (value or "").strip().lower().replace(",", "")
    m = re.search(r"([\d.]+)\s*(ms|s\b)?", raw)
    if not m:
        return ("INFO", "#64748B")
    n = float(m.group(1))
    unit = m.group(2)
    # Time metrics are judged in seconds below, blocking metrics in milliseconds.
    if "CLS" not in lab:
        if unit == "ms" and ("LCP" in lab or "FCP" in lab or "TTFB" in lab):
            n /= 1000
        elif unit == "s" and ("INP" in lab or "TBT" in lab):
            n *= 1000
    if "LCP" in lab or "FCP" in lab or "TTFB" in lab:
        if "FCP" in lab:
            if n <= 1.8:
                return ("GOOD", "#16A34A")
            if n <= 3.0:
                return ("NEEDS IMPROVEMENT", "#D97706")
            return ("POOR", "#DC2626")
        if "TTFB" in lab:
            if n <= 0.8:
                return ("GOOD", "#16A34A")
            if n <= 1.8:
                return ("NEEDS IMPROVEMENT", "#D97706")
            return ("POOR", "#DC2626")
        if n <= 2.5:
            return ("GOOD", "#16A34A")
        if n <= 4.0:
            return ("NEEDS IMPROVEMENT", "#D97706")
        return ("POOR", "#DC2626")
    if "CLS" in lab:
        if n <= 0.1:
            return ("GOOD", "#16A34A")
        if n <= 0.25:
            return ("NEEDS IMPROVEMENT", "#D97706")
        return ("POOR", "#DC2626")
    if "INP" in lab or "TBT" in lab:
        if n <= 200:
            return ("GOOD", "#16A34A")
        if n <= 500:
            return ("NEEDS IMPROVEMENT", "#D97706")
        return ("POOR", "#DC2626")
    return ("INFO", "#64748B")


def _code_block(code: str, label: str | None = None) -> str:
    """Render a copy-paste code block with a working Copy button."""
    if not code:
        return ""
    lab = label or "RECOMMENDED JSON-LD — ADD TO PAGE <HEAD>"
    return (
        '<div class="code-wrap">'
        f'<div class="code-head"><span class="code-lab">{_e(lab)}</span>'
        '<button type="button" class="copy-btn" data-copy>Copy code</button></div>'
        f'<pre class="code">{_e(code)}</pre>'
        '</div>'
    )


def _copy_script() -> str:
    return """<script>
document.querySelectorAll('[data-copy]').forEach(function(btn){
  btn.addEventListener('click', function(){
    var pre = btn.closest('.code-wrap').querySelector('pre');
    if (!pre) return;
    var text = pre.textContent || '';
    function done(){ btn.textContent = 'Copied!'; btn.classList.add('copied');
      setTimeout(function(){ btn.textContent = 'Copy code'; btn.classList.remove('copied'); }, 1600); }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done).catch(function(){
        var ta = document.createElement('textarea'); ta.value = text;
        document.body.appendChild(ta); ta.select(); document.execCommand('copy');
        document.body.removeChild(ta); done();
      });
    }
  });
});
document.querySelectorAll('[data-expand]').forEach(function(btn){
  btn.addEventListener('click', function(){
    var boxes = document.querySelectorAll('details.devbox');
    var opening = Array.prototype.some.call(boxes, function(d){ return !d.open; });
    Array.prototype.forEach.call(boxes, function(d){ d.open = opening; });
    btn.textContent = (opening ? '🔧 Collapse all technical details'
                               : '🔧 Expand all technical details');
  });
});
document.querySelectorAll('a.toc-a[href^="#"]').forEach(function(a){
  a.addEventListener('click', function(e){
    var id = a.getAttribute('href'); if (!id || id === '#') return;
    var el = document.querySelector(id); if (!el) return;
    e.preventDefault(); el.scrollIntoView({behavior:'smooth', block:'start'});
  });
});
</script>"""


def render_seo_monday_html(spec: dict) -> str:
    """Render executive or deep-dive SEO HTML from a seo_* report_variant spec."""
    variant = (spec.get("report_variant") or "").lower()
    if variant == "seo_deep_dive":
        return _render_deep_dive(spec)
    return _render_executive(spec)


def _pills(cats: list) -> str:
    # An unmeasured category shows a dash, not a number. Printing 0 - or the 50 this used
    # to be given - states a verdict on something nobody assessed.
    def pill(c: dict) -> str:
        measured = c.get("score") is not None
        colour = _score_color(int(c.get("score") or 0)) if measured else "#94A3B8"
        value = int(c["score"]) if measured else "—"
        return (
            f'<div class="pill" style="border-color:{colour}33">'
            f'<div class="pill-score" style="color:{colour}">{value}</div>'
            f'<div class="pill-name">{_e(c.get("name"))}</div>'
            f'<div class="pill-status" style="color:{colour}">{_e(c.get("status"))}</div>'
            f"</div>"
        )
    return "".join(pill(c) for c in cats)


def _render_executive(spec: dict) -> str:
    preview = spec.get("preview") or spec
    clean = _e((preview.get("meta") or {}).get("host") or preview.get("title") or "SEO Audit")
    overall = int(preview.get("overall") or spec.get("score") or 0)
    col = _score_color(overall)
    cats = [c for c in (preview.get("categories") or []) if c.get("id") != "overall"]
    meta = preview.get("meta") or {}
    counts = preview.get("counts") or {}

    # An empty box rendered as a bare dash, which reads as "not filled in" rather than as
    # the finding it is - a site with no critical issues has been told nothing. Each box
    # says what its own emptiness means.
    boxes = [
        ("Key Strengths", "#15803D", "#F0FDF4", "#BBF7D0", preview.get("strengths") or [],
         "No verified strengths recorded in this crawl"),
        ("Critical Gaps", "#B91C1C", "#FEF2F2", "#FECACA", preview.get("gaps") or [],
         "None — no critical issues found in this crawl"),
        ("Quick Wins", "#B45309", "#FFFBEB", "#FDE68A",
         [q.get("title") if isinstance(q, dict) else q for q in (preview.get("quick_wins") or [])],
         "None — every open issue needs more than a week"),
        # Outstanding issues that take more than a week - not achievements. Titled
        # "Long-Term Wins" this box listed "Lighthouse performance score 84/100" and
        # "CLS is 0.246" as things the site had won.
        ("Longer-Term Fixes", "#1D4ED8", "#EFF6FF", "#BFDBFE", preview.get("long_term_wins") or [],
         "Nothing outstanding beyond the items above"),
    ]
    box_html = "".join(
        f'<div class="ebox" style="background:{bg};border-color:{bd}">'
        f'<div class="ebox-t" style="color:{fg}">{_e(title)}</div><ul>'
        + "".join(f"<li>{_e(i)}</li>" for i in (items or [empty]))
        + "</ul></div>"
        for title, fg, bg, bd, items, empty in boxes
    )
    toc = "".join(
        f'<a class="toc-a" href="#exec-{_e(c.get("id"))}">'
        f'{_e(c.get("icon") or "")} {int(c.get("index") or 0)}. {_e(c.get("name"))}</a>'
        for c in cats
    )
    category_html = ""
    for c in cats:
        # None means the check never ran; the badge says so instead of printing a number.
        sc = int(c.get("score") or 0)
        badge = f"SCORE: {sc}/100" if c.get("score") is not None else "NOT MEASURED"
        badge_colour = _score_color(sc) if c.get("score") is not None else "#94A3B8"
        verified = "".join(
            f'<li><span class="ok">✓</span><div><b>{_e(p.get("title"))}</b>'
            f'<p>{_e(p.get("detail") or "")}</p></div></li>'
            for p in (c.get("present") or [])
        ) or '<li class="muted">No positive signal verified in this crawl.</li>'
        finding_rows = list(c.get("issues") or []) or _score_shortfall_findings(c)
        if finding_rows:
            findings = "".join(
                f'<li><span class="warn">!</span><div><b>{_e(i.get("title"))}</b>'
                f'<p>{_e(i.get("detail") or "")}</p></div></li>'
                for i in finding_rows
            )
        else:
            findings = '<li class="muted">No issue detected in the sampled evidence.</li>'
        category_html += f"""
<section class="cat-card" id="exec-{_e(c.get("id"))}">
  <div class="cat-head">
    <h2>{_e(c.get("icon") or "")} {int(c.get("index") or 0)}. {_e(c.get("name"))}</h2>
    <span class="badge" style="background:{badge_colour}22;color:{badge_colour}">{badge}</span>
  </div>
  <div class="cat-grid">
    <div><h3 class="verified-h">✓ What was verified</h3><ul class="summary-list">{verified}</ul></div>
    <div><h3 class="findings-h">⚠ Findings</h3><ul class="summary-list">{findings}</ul></div>
  </div>
</section>
"""

    return _shell(
        title=f"SEO Executive — {clean}",
        body=f"""
{_hero(preview, meta, counts, clean)}
<section class="score-row">
  <div class="ring" style="--c:{col}"><div class="ring-n">{overall}</div><div class="ring-d">/ 100</div></div>
  <div class="score-copy">
    <h2 style="color:{col}">{_e(preview.get("overall_label") or "")} · Grade {_e(preview.get("grade") or "")}</h2>
    <p>{_e(preview.get("summary_blurb") or "")}</p>
  </div>
</section>
{_breakdown_block(_overall_cat(preview))}
{_projection_block(preview)}
{_since_last_block(preview)}
<section class="pills">{_pills(cats)}</section>
<section class="eboxes">{box_html}</section>
{_scope_block(meta)}
<section class="toc"><h3>📋 Report Sections</h3><div class="toc-row">{toc}</div>
  <button type="button" class="expand-all" data-expand>🔧 Expand all technical details</button>
</section>
{category_html}
<footer class="foot">Executive Report · Detected by Reese · SEO Specialist</footer>
""",
    )


def _hero(preview: dict, meta: dict, counts: dict, clean: str) -> str:
    return f"""
<header class="hero">
  <p class="eyebrow">🔍 SEO Audit Report</p>
  <h1>{_e(preview.get("title") or f"{clean} — Deep-Dive SEO Audit")}</h1>
  <p class="sub">{_e(preview.get("subtitle") or "")}</p>
  <div class="meta-bar">
    <div><span>Domain Audited</span><b>{_e(meta.get("host") or clean)}</b></div>
    <div><span>Audit Date</span><b>{_e(meta.get("audit_date") or "")}</b></div>
    <div><span>Sitemap Size</span><b>{_e(meta.get("sitemap_urls") or meta.get("pages_audited") or "—")} URLs</b></div>
    <div><span>Pages Crawled</span><b>{_e(meta.get("pages_audited") or "—")}</b></div>
    <div><span>Tech Stack</span><b>{_e(meta.get("tech_stack") or "Unverified")}</b></div>
    <div><span>Issues</span><b>{_e(counts.get("critical", 0))} critical · {_e(counts.get("warnings", 0))} warnings</b></div>
  </div>
</header>
"""


def _scope_block(meta: dict) -> str:
    """The exact URLs this run opened.

    "Pages Crawled: 8" against a 222-URL sitemap tells a reader the audit was a sample but
    not which sample, and every finding underneath is a statement about those eight pages
    and no others. Without the list, "breadcrumbs absent on 7 inner pages" cannot be
    distinguished from "absent site-wide", a developer cannot check whether the page they
    were about to open was even examined, and a second run over different pages looks like
    the site changed. It is the first thing an engineer receiving this needs.
    """
    urls = meta.get("crawled_pages") or []
    if not urls:
        return ""
    items = "".join(f"<li>{_e(u)}</li>" for u in urls)
    return f"""
<section class="scope">
  <h3>🧭 Pages examined in this audit</h3>
  <p class="scope-note">{_e(meta.get("crawl_coverage") or f"{len(urls)} pages")} ·
     every finding below refers to these pages only.</p>
  <ol class="scope-list">{items}</ol>
</section>
"""


def _cwv_block(psi: dict | None) -> str:
    if not psi or psi.get("error"):
        return (
            '<div class="cwv"><p class="muted">PageSpeed data was not available for this run.</p></div>'
        )

    def rows_from(src: dict, labs: list[tuple[str, str]]) -> list[tuple[str, str]]:
        out = []
        for lab, key in labs:
            if src.get(key) is not None:
                out.append((lab, str(src.get(key))))
        return out

    lab_rows = rows_from(psi, (("LCP", "lcp"), ("FCP", "fcp"), ("CLS", "cls"), ("TBT", "tbt"), ("TTFB", "ttfb")))
    field_rows: list[tuple[str, str]] = []
    if psi.get("field_lcp_ms") is not None:
        field_rows.append(("LCP", f"{round(float(psi['field_lcp_ms']) / 1000, 1)}s"))
    if psi.get("field_inp_ms") is not None:
        field_rows.append(("INP", f"{int(psi['field_inp_ms'])}ms"))
    if psi.get("field_cls") is not None:
        cls_v = float(psi["field_cls"])
        if cls_v > 1:
            cls_v = cls_v / 100
        field_rows.append(("CLS", f"{cls_v:.2f}"))

    desk = psi.get("desktop") if isinstance(psi.get("desktop"), dict) else None
    desk_rows = rows_from(desk or {}, (("LCP", "lcp"), ("INP", "inp"), ("CLS", "cls"), ("TTFB", "ttfb"), ("FCP", "fcp")))

    def cards(rows: list[tuple[str, str]], title: str) -> str:
        if not rows:
            return ""
        cells = ""
        for lab, val in rows:
            status, color = _metric_tone(lab, val)
            cells += (
                f'<div class="mcard"><div class="mdot" style="background:{color}"></div>'
                f'<div class="mlab">{_e(lab)}</div><div class="mval">{_e(val)}</div>'
                f'<div class="mst" style="color:{color}">{status}</div></div>'
            )
        return f'<div class="mgroup"><h3>{_e(title)}</h3><div class="mrow">{cells}</div></div>'

    # The verdict comes from real users when we have them.
    #
    # Judged over lab + field + desktop together, one POOR anywhere failed the site: a page
    # whose Chrome UX Report says LCP 1.4s, INP 120ms and CLS 0.00 - all three GOOD, i.e.
    # passing on the data Google actually ranks on - was headed "CWV STATUS: FAILED" because
    # a single throttled lab load measured 20.2s. Lab is a diagnostic for finding the cause;
    # the assessment is the field. Where there is no field data the lab is all there is, and
    # the note says which one produced the verdict either way.
    judged_on, judged_rows = ("real-user (CrUX) data", field_rows) if field_rows else (
        "lab measurements only - no real-user data for this URL yet", lab_rows + desk_rows)
    failed = any(_metric_tone(l, v)[0] == "POOR" for l, v in judged_rows)
    needs = any(_metric_tone(l, v)[0] == "NEEDS IMPROVEMENT" for l, v in judged_rows)
    status = "FAILED" if failed else "NEEDS IMPROVEMENT" if needs else "PASSING"
    status_col = "#DC2626" if failed else "#D97706" if needs else "#16A34A"
    lab_worse = bool(field_rows) and any(
        _metric_tone(l, v)[0] == "POOR" for l, v in lab_rows + desk_rows)
    note = (
        ("Core Web Vitals problems that can impact Google Search rankings."
         if failed else
         "Some metrics need improvement — monitor Core Web Vitals in Search Console."
         if needs else
         "Core Web Vitals are within Google's thresholds.")
        + f" Assessed on {judged_on}."
        + (" A lab run scored worse - that is a single throttled load, useful for finding "
           "the cause but not what the site is graded on." if lab_worse and not failed else "")
    )
    groups = (
        cards(field_rows, "📱 MOBILE — Real-World CrUX")
        + cards(lab_rows, "📱 MOBILE — Lab (Lighthouse)")
        + cards(desk_rows, "🖥️ DESKTOP")
    )
    return f"""
<div class="cwv">
  <div class="cwv-status" style="background:{status_col}18;color:{status_col};border-color:{status_col}44">
    <span class="cwv-dot" style="background:{status_col}"></span>
    <strong>CWV STATUS: {status}</strong>
  </div>
  <p class="cwv-note">{_e(note)}</p>
  {groups or '<p class="muted">No CWV metrics returned.</p>'}
</div>
"""


def _score_shortfall_findings(c: dict | None) -> list[dict]:
    """Why a sub-100 score is not a clean bill of health when no issue cards are shown.

    Category scores are mostly checklist formulas (Local SEO awards points for phone,
    maps, schema…). Missing a signal never becomes an `issues` row — it just never
    earns those points — so the executive card used to print "85/100" beside
    "No issue detected". Name the uncredited inputs instead of pretending the section
    is clean.

    Caller must only invoke this when the issue list being rendered is empty.
    """
    if not c or c.get("score") is None or int(c["score"]) >= 100:
        return []

    steps = c.get("breakdown") or []
    losses = [
        s for s in steps
        if not s.get("is_input") and isinstance(s.get("delta"), int) and s["delta"] < 0
    ]
    if losses:
        parts = ", ".join(
            f'{s.get("label") or "Issue"} ({s["delta"]:+d})' for s in losses[:4]
        )
        more = f", +{len(losses) - 4} more" if len(losses) > 4 else ""
        return [{
            "title": f"{100 - int(c['score'])} points off this category",
            "detail": f"From: {parts}{more}.",
        }]

    gaps: list[dict] = []
    inputs = [s for s in steps if s.get("is_input")]
    for s in inputs:
        label = (s.get("label") or "Signal").strip()
        detail = str(s.get("detail") or "").strip()
        pts = s.get("delta")
        detail_l = detail.lower()
        unpaid = (
            (isinstance(pts, int) and pts == 0)
            or detail_l in ("fail", "no", "not found", "missing")
            or detail_l.startswith("not found")
            or detail_l.startswith("no ")
            or "not measured" in detail_l
            or "unavailable" in detail_l
        )
        if not unpaid:
            continue
        if isinstance(pts, int) and pts == 0:
            tip = (f"{detail}. " if detail else "") + (
                "This signal was not awarded toward the category score."
            )
        else:
            tip = (f"{detail}. " if detail else "") + "This readiness check did not pass."
        gaps.append({"title": f"{label} not credited", "detail": tip})
    if gaps:
        return gaps

    # Formula ceiling / partial credit with no zero-point row (e.g. content depth band).
    if any("cap" in str(s.get("detail") or "").lower() for s in inputs):
        parts = "; ".join(
            f'{s.get("label")}: {s.get("detail") or "counted"}' for s in inputs[:5]
        )
        return [{
            "title": f"Readiness score {int(c['score'])}/100 — no open faults",
            "detail": (
                "Nothing broken in the crawl sample; the number is a checklist formula "
                f"(not a clean/dirty grade). How it was built: {parts}."
            ),
        }]

    credited = sum(
        int(s["delta"]) for s in inputs
        if isinstance(s.get("delta"), int) and s["delta"] > 0
    )
    if credited and credited < 100:
        parts = "; ".join(
            f'{s.get("label")}: {s.get("detail") or ("+" + str(s["delta"]))}'
            for s in inputs[:5]
        )
        return [{
            "title": f"Readiness score {int(c['score'])}/100 — no open faults",
            "detail": (
                "Nothing flagged as broken. Points below 100 are checklist credit not "
                f"earned yet. Credited so far: {parts}."
            ),
        }]
    return []


def _points_off_line(c: dict | None) -> str:
    """Say what cost the points, in the section itself.

    "82/100" sitting directly above "No issues flagged in this section" reads as a
    contradiction. The deduction is real and its reasons are already computed - they just
    live inside the collapsed "How this score was calculated" toggle, so the one reader who
    needs them is the one least likely to open it. Named inline instead.
    """
    if not c or c.get("score") is None or int(c["score"]) >= 100:
        return ""
    losses = [s for s in (c.get("breakdown") or [])
              if not s.get("is_input") and isinstance(s.get("delta"), int) and s["delta"] < 0]
    if losses:
        parts = ", ".join(f'{_e(s.get("label"))} ({s["delta"]:+d})' for s in losses[:4])
        more = f", +{len(losses) - 4} more" if len(losses) > 4 else ""
        return (f'<p class="muted" style="padding:0 20px 16px">Nothing here needs its own fix - '
                f'the {100 - int(c["score"])} points off come from: {parts}{more}.</p>')
    # Checklist shortfalls (uncredited signals) — same contradiction, different shape.
    gaps = _score_shortfall_findings(c)
    if not gaps:
        return ""
    if len(gaps) == 1:
        g = gaps[0]
        return (f'<p class="muted" style="padding:0 20px 16px"><b>{_e(g.get("title"))}</b> — '
                f'{_e(g.get("detail") or "")}</p>')
    items = "".join(
        f'<li><b>{_e(g.get("title"))}</b> — {_e(g.get("detail") or "")}</li>' for g in gaps[:5]
    )
    return (f'<div class="muted" style="padding:0 20px 16px">'
            f'<p style="margin:0 0 6px">Score is below 100 because these readiness signals '
            f'were not credited (not open crawl faults):</p>'
            f'<ul style="margin:0;padding-left:18px">{items}</ul></div>')


def _issue_cards(issues: list[dict], c: dict | None = None) -> str:
    """One card, two readers.

    The founder and the engineer were handed the same block of text. A founder deciding
    whether this matters has to read past a list of twenty URLs, a per-page measurement and
    a JSON-LD snippet to reach the sentence they needed; an engineer has to read the
    business rationale again on every card to reach the addresses. Neither audience is
    served by the other's half, so the verdict stays open and the working detail - where,
    what was measured, the fix, the code - sits behind one disclosure.
    """
    out = []
    for e in issues or []:
        sev = (e.get("severity") or "info").lower()
        border = _sev_border(sev)
        fix = " → ".join(e.get("fix_steps") or []) or (e.get("recommendation") or "")
        impact = e.get("impact") or e.get("why_matters") or ""
        code_html = _code_block(e.get("schema_code") or "", e.get("code_label"))
        # Where to go and what was seen there. The card printed why_matters and fell back to
        # the evidence only when there was no why_matters - so on every finding that had
        # both, the measured detail (which page, how many, which values) never reached the
        # page a developer opens. All that survived was the general reason the issue matters,
        # which is the one part they do not need in order to fix it.
        all_pages = e.get("affected_pages") or []
        # Whether this was measured is decided by the builder, not re-guessed from the text.
        #
        # Reading the evidence and inferring from it put "Not measured - raised by the audit
        # model from the page content" on "Off-page authority not measured in this crawl" -
        # a deterministic coverage note we write ourselves, about the audit's own reach. The
        # finding already carries the answer: `verified` is False only for a model finding
        # no crawl signal could be matched to, and a coverage note is measuring nothing on
        # purpose.
        evidence = e.get("evidence") or ""
        if _is_placeholder_evidence(evidence):
            evidence = ""
        unverified = (
            '<p class="iunverified">Not measured - raised by the audit model from the page '
            'content, with no crawl signal isolating it. Confirm before scheduling work.</p>'
            if e.get("verified") is False and not e.get("coverage_note") else ""
        )
        # What the founder reads without opening anything: the verdict, why it matters, who
        # owns it. `impact` is the same sentence as `why_matters` on most findings, so
        # printing both made the summary read twice as long and say the same thing.
        summary = e.get("why_matters") or evidence
        extra_impact = (f'<p class="iimpact">☑ Impact: {_e(impact)}</p>'
                        if impact and impact.strip() != (summary or "").strip() else "")

        # What the engineer opens: every affected URL - not the first four - plus what was
        # measured on them, the fix, and any snippet to paste.
        dev_rows = ""
        if all_pages:
            links = "".join(f"<li>{_e(u)}</li>" for u in all_pages)
            dev_rows += (f'<div class="devrow"><b>Affected URLs ({len(all_pages)})</b>'
                         f'<ol class="devurls">{links}</ol></div>')
        if evidence:
            dev_rows += f'<div class="devrow"><b>Measured</b><p>{_e(evidence)}</p></div>'
        if fix:
            dev_rows += f'<div class="devrow"><b>Fix</b><p>{_e(fix)}</p></div>'
        if code_html:
            dev_rows += f'<div class="devrow">{code_html}</div>'
        dev_block = (
            '<details class="devbox"><summary>&#128295; Show technical details</summary>'
            f'<div class="devbody">{dev_rows}</div></details>'
        ) if dev_rows else ""

        out.append(
            f'<article class="icard" style="border-left-color:{border}">'
            f'<div class="icard-h"><h3>{_e(e.get("title"))}</h3>'
            f'<span class="sev" style="background:{border}">{sev.upper()}</span></div>'
            f'<p class="ibody">{_e(summary)}</p>'
            + unverified
            + extra_impact
            + f'<p class="imeta">{_e(e.get("category") or "")}'
            f'{" · " + _e(e.get("priority")) if e.get("priority") else ""}'
            f'{" · Owner: " + _e(e.get("owner") or e.get("ready_for") or "")}'
            f'{" · " + str(len(all_pages)) + " page(s) affected" if all_pages else ""}</p>'
            + dev_block
            + "</article>"
        )
    return ("".join(out) or _points_off_line(c)
            or '<p class="muted" style="padding:0 20px 16px">No issues flagged in this section.</p>')


def _table(headers: list[str], rows: list[list[Any]], caption: str = "") -> str:
    if not rows:
        return ""
    head = "".join(f"<th>{_e(h)}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{_e(c)}</td>" for c in row) + "</tr>" for row in rows
    )
    cap = f'<p class="tbl-cap">{_e(caption)}</p>' if caption else ""
    return f'{cap}<div class="tbl-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _extra_sections_html(sections: list) -> str:
    """Render the deterministic add-on analyses (cannibalisation, heading gaps, link
    graph, decay) that are computed from the audit's own crawl - see
    seo_report_builder._build_advanced_sections."""
    if not sections:
        return ""
    out = []
    for s in sections:
        if not isinstance(s, dict):
            continue
        tbl = s.get("table") or {}
        headers, rows = tbl.get("headers") or [], tbl.get("rows") or []
        if not rows:
            continue
        out.append(
            f'<section class="cat"><h2>{_e(s.get("icon") or "")} {_e(s.get("heading") or "")}</h2>'
            f'<p class="cat-note">{_e(s.get("note") or "")}</p>'
            + _table(headers, rows) + "</section>"
        )
    return "".join(out)


def _since_last_block(preview: dict) -> str:
    """Movement since the previous audit of this site - fixed, new, and score changes."""
    d = preview.get("since_last_audit") or {}
    if not (d.get("fixed") or d.get("new") or d.get("categories_moved")
            or d.get("measured_in_one_only")):
        return ""
    parts = []
    for m in d.get("categories_moved") or []:
        arrow = "&uarr;" if m["delta"] > 0 else "&darr;"
        colour = "#16A34A" if m["delta"] > 0 else "#DC2626"
        parts.append(f'<li style="color:{colour}">{arrow} {_e(m["name"])} '
                     f'{_e(m["was"])} &rarr; {_e(m["now"])}</li>')
    for v in (d.get("value_changed") or [])[:6]:
        parts.append(f'<li style="color:#334155">&#8644; {_e(v["now"])} '
                     f'<span style="color:#94A3B8">(was: {_e(v["was"])})</span></li>')
    for t in (d.get("fixed") or [])[:6]:
        parts.append(f'<li style="color:#16A34A">&check; Fixed: {_e(t)}</li>')
    for t in (d.get("new") or [])[:6]:
        parts.append(f'<li style="color:#B45309">&plus; New: {_e(t)}</li>')
    still = d.get("unchanged_count") or 0
    if still:
        parts.append(f'<li style="color:#64748B">{still} finding(s) unchanged</li>')
    one_sided = d.get("measured_in_one_only") or []
    if one_sided:
        parts.append(f'<li style="color:#64748B">Not compared: {_e(", ".join(one_sided))} - '
                     'measured in only one of the two audits</li>')
    return (
        '<section class="alerts" style="border-color:#BFDBFE;border-left-color:#2563EB">'
        '<div class="alhead">&#128260; Since the last audit of this site</div>'
        f'<ul style="margin:8px 0 0;padding-left:18px;line-height:1.7">{"".join(parts)}</ul>'
        '</section>'
    )


def _projection_block(preview: dict) -> str:
    """What the score becomes if the best-value fixes land.

    The report listed what was wrong and how hard each fix was and stopped there, so ten
    findings gave no answer to the only question a founder actually has: which three are
    worth this week.
    """
    w = preview.get("projected_wins") or {}
    if not w.get("items"):
        return ""
    rows = "".join(
        f'<li><b>+{_e(i.get("points"))}</b> &nbsp;{_e(i.get("title"))}'
        f'<span style="color:#64748B"> · {_e(i.get("effort"))} effort</span></li>'
        for i in w["items"]
    )
    return (
        '<section class="alerts" style="border-color:#BBF7D0;border-left-color:#16A34A">'
        f'<div class="alhead">&#127919; Fix these {len(w["items"])} and the score goes '
        f'{_e(w.get("now"))} &rarr; {_e(w.get("projected"))}</div>'
        f'<ul style="margin:8px 0 0;padding-left:18px;line-height:1.7">{rows}</ul>'
        '</section>'
    )


def _overall_cat(preview: dict) -> dict:
    """The overall-score entry, which the category strip deliberately leaves out.

    The headline number is the one repeated to a team, and it arrived with nothing behind
    it - asked "how is it 60?" there was no answer anywhere on the page.
    """
    for c in preview.get("categories") or []:
        if c.get("id") == "overall":
            return c
    return {}


def _breakdown_block(c: dict) -> str:
    """Show the arithmetic. A bare "36/100" can only be trusted or dismissed; the
    steps let a reader check it and see which fix buys back the most."""
    steps = c.get("breakdown") or []
    # Open whenever there is anything to show. Requiring a penalty meant the sections that
    # most needed the explanation - a score under 100 with no findings at all - were the
    # only ones that never got one.
    if len(steps) < 2:
        return ""
    if not any(s.get("is_input") for s in steps) and len(steps) < 3:
        return ""
    rows = ""
    for s in steps:
        delta = s.get("delta")
        if s.get("is_input"):
            # What the starting score was read off, not a deduction from it.
            shown = f"{delta:+d}" if isinstance(delta, int) else _e(s.get("detail") or "")
            rows += (
                f'<tr><td style="padding:3px 10px 3px 0;color:#94A3B8">'
                f'{_e(s.get("label"))}</td>'
                f'<td colspan="2" style="padding:3px 0;text-align:right;color:#94A3B8;'
                f'font-variant-numeric:tabular-nums">{_e(shown)}</td></tr>'
            )
            continue
        if delta is None:
            weight, colour, shown = "600", "#0F172A", ""
        else:
            weight, colour, shown = "400", "#DC2626", f"{delta:+d}"
        rows += (
            f'<tr><td style="padding:3px 10px 3px 0;color:#475569">{_e(s.get("label"))}</td>'
            f'<td style="padding:3px 10px;text-align:right;color:{colour};'
            f'font-variant-numeric:tabular-nums">{_e(shown)}</td>'
            f'<td style="padding:3px 0;text-align:right;font-weight:{weight};'
            f'font-variant-numeric:tabular-nums">{int(s.get("running") or 0)}</td></tr>'
        )
    return (
        '<details style="padding:0 20px 10px"><summary style="cursor:pointer;'
        'font-size:12px;color:#64748B">How this score was calculated</summary>'
        '<div style="overflow-x:auto"><table style="font-size:12px;margin-top:8px;'
        f'border-collapse:collapse">{rows}</table></div></details>'
    )


def _render_deep_dive(spec: dict) -> str:
    preview = spec.get("preview") or spec
    clean = (preview.get("meta") or {}).get("host") or "site"
    overall = int(preview.get("overall") or 0)
    col = _score_color(overall)
    cats = [c for c in (preview.get("categories") or []) if c.get("id") != "overall"]
    meta = preview.get("meta") or {}
    counts = preview.get("counts") or {}
    psi = spec.get("psi") or preview.get("psi")
    issues = preview.get("issues") or spec.get("issues") or []
    tables = preview.get("tables") or {}
    roadmap = preview.get("roadmap") or {}
    code_fixes = preview.get("code_fixes") or []
    extra_html = _extra_sections_html(spec.get("extra_sections")
                                      or preview.get("extra_sections") or [])

    by_cat: dict[str, list] = {}
    for e in issues:
        key = e.get("category_id") or e.get("category") or "SEO"
        by_cat.setdefault(str(key), []).append(e)

    toc = "".join(
        f'<a class="toc-a" href="#sec-{_e(c.get("id"))}">'
        f'{_e(c.get("icon") or "")} {int(c.get("index") or 0)}. {_e(c.get("name"))}</a>'
        for c in cats
    )
    toc += '<a class="toc-a" href="#sec-plan">🚀 Action Plan</a><a class="toc-a" href="#sec-code">💻 Code Fixes</a>'

    def section_table(cid: str) -> str:
        if cid == "technical":
            rows = [[r.get("check"), r.get("status"), r.get("detail")]
                    for r in (tables.get("technical_checklist") or [])]
            return _table(["Technical Check", "Status", "Detail"], rows)
        if cid == "onpage":
            # On-page is more than "does an H1 exist": the title's LENGTH decides whether it
            # survives the SERP, H2 count shows whether the page is structured at all, and
            # alt coverage is per-page work. All of it was already crawled and thrown away.
            rows = [[r.get("page"), r.get("title"), r.get("title_len"), r.get("h1"),
                     r.get("h2"), r.get("meta"), r.get("words"), r.get("alt"), r.get("issues")]
                    for r in (tables.get("onpage_table") or [])]
            return _table(["Page", "Title Tag", "Len", "H1", "H2s", "Meta Desc",
                           "Words", "Img alt", "Issues"], rows)
        if cid == "schema":
            rows = [[r.get("type"), r.get("page"), r.get("status"), r.get("priority")]
                    for r in (tables.get("schema_table") or [])]
            return _table(["Schema Type", "Page", "Status", "Priority"], rows)
        if cid == "social":
            rows = [[r.get("page"), r.get("og_title"), r.get("og_image"), r.get("twitter")]
                    for r in (tables.get("social_table") or [])]
            return _table(["Page", "og:title", "og:image", "twitter:card"], rows)
        if cid == "offpage":
            rows = [[r.get("signal"), r.get("status"), r.get("detail")]
                    for r in (tables.get("offpage_table") or [])]
            return _table(["Signal", "Status", "Detail"], rows)
        if cid == "local":
            rows = [[r.get("signal"), r.get("status"), r.get("notes")]
                    for r in (tables.get("local_table") or [])]
            return _table(["Local SEO Signal", "Status", "Notes"], rows)
        if cid == "keyword":
            rows = [[r.get("page"), r.get("title_signal"), r.get("location_modifier"), r.get("action")]
                    for r in (tables.get("keyword_table") or [])]
            return _table(["Page", "Title Signal", "Location Modifier", "Recommended Action"], rows)
        if cid == "competitor":
            rows = [[r.get("signal"), r.get("us"), r.get("benchmark")]
                    for r in (tables.get("competitor_table") or [])]
            return _table(["SEO Signal", "This Site", "Best-Practice Benchmark"], rows,
                          caption="Compared to crawlable SEO hygiene — not invented competitor DA scores.")
        return ""

    def present_block(category: dict) -> str:
        rows = category.get("present") or []
        if not rows:
            return ""
        items = "".join(
            f'<li><span class="ok">✓</span><div><b>{_e(r.get("title"))}</b>'
            f'<p>{_e(r.get("detail") or "")}</p></div></li>'
            for r in rows
        )
        return (
            '<div class="present"><h3>✓ What was verified</h3>'
            f'<ul class="present-list">{items}</ul></div>'
        )


    cat_blocks = ""
    for c in cats:
        cid = c.get("id") or ""
        owned = by_cat.get(cid) or []
        sc = int(c.get("score") or 0)
        badge = f"SCORE: {sc}/100" if c.get("score") is not None else "NOT MEASURED"
        badge_colour = _score_color(sc) if c.get("score") is not None else "#94A3B8"
        cwv = _cwv_block(psi) if cid == "technical" else ""
        cat_blocks += f"""
<section class="cat-card" id="sec-{_e(cid)}">
  <div class="cat-head">
    <h2>{_e(c.get("icon") or "")} {int(c.get("index") or 0)}. {_e(c.get("name"))}</h2>
    <span class="badge" style="background:{badge_colour}22;color:{badge_colour}">{badge}</span>
  </div>
  {f'<div class="cat-head" style="border:0"><h3 style="margin:0;font-size:14px">⚡ Core Web Vitals</h3></div>{cwv}' if cwv else ""}
  {_breakdown_block(c)}
  <div style="padding:4px 20px 8px">{section_table(cid)}</div>
  {present_block(c)}
  {_issue_cards(owned, c)}
</section>
"""

    def roadmap_block(title: str, items: list) -> str:
        if not items:
            return ""
        lis = "".join(
            f"<li><b>{_e(i.get('action'))}</b>"
            f"<span class='tag'>{_e(i.get('severity') or i.get('priority'))}</span>"
            f"<p>{_e(i.get('impact') or '')} · {_e(i.get('owner') or '')} · {_e(i.get('effort') or '')}</p></li>"
            for i in items
        )
        return f'<div class="road-block"><h3>{_e(title)}</h3><ol class="road">{lis}</ol></div>'

    plan_html = f"""
<section class="plan" id="sec-plan">
  <h2>🚀 Prioritized Action Plan</h2>
  {roadmap_block("⚡ Quick Wins — Do This Week (0–14 Days)", roadmap.get("quick") or [])}
  {roadmap_block("📅 Medium Term — 30–90 Days", roadmap.get("medium") or [])}
  {roadmap_block("🏁 Longer Term — 90+ Days", roadmap.get("long") or [])}
</section>
"""

    code_html = ""
    for fx in code_fixes:
        code_html += (
            f'<div class="fix-block"><h3>{_e(fx.get("title"))}</h3>'
            f'{_code_block(fx.get("code") or "", fx.get("label"))}'
            '</div>'
        )
    code_section = f"""
<section class="plan" id="sec-code">
  <h2>💻 Code Fix Reference</h2>
  {code_html or '<p class="muted">No copy-paste snippets for this run.</p>'}
</section>
"""

    return _shell(
        title=f"{clean} — Deep-Dive SEO Audit",
        body=f"""
{_hero(preview, meta, counts, clean)}
<section class="score-row">
  <div class="ring" style="--c:{col}"><div class="ring-n">{overall}</div><div class="ring-d">/ 100</div></div>
  <div class="score-copy">
    <h2 style="color:{col}">{_e(preview.get("overall_label") or f"Overall SEO Health: {overall}/100")}</h2>
    <p>{_e(preview.get("summary_blurb") or "")}</p>
  </div>
</section>
{_breakdown_block(_overall_cat(preview))}
{_projection_block(preview)}
{_since_last_block(preview)}
<section class="pills">{_pills(cats)}</section>
{_scope_block(meta)}
<section class="toc"><h3>📋 Report Sections</h3><div class="toc-row">{toc}</div>
  <button type="button" class="expand-all" data-expand>🔧 Expand all technical details</button>
</section>
{cat_blocks}
{extra_html}
{plan_html}
{code_section}
<footer class="foot">Deep Dive · Detected by Reese · SEO Specialist · Evidence from live crawl + PageSpeed where available · Off-page DA/backlinks omitted unless a link tool is connected</footer>
""",
    )


def _shell(*, title: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>{_e(title)}</title>
<style>
:root{{--ink:#0F172A;--muted:#64748B;--line:#E5E7EB;--bg:#F3F4F6}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);
  font-family:Inter,Segoe UI,system-ui,sans-serif;line-height:1.5}}
.hero{{background:#0B1F3A;color:#fff;padding:36px 28px 28px}}
.eyebrow{{font-size:11px;letter-spacing:.14em;text-transform:uppercase;opacity:.55;margin:0 0 8px;font-weight:700}}
.hero h1{{margin:0;font-size:28px;letter-spacing:-.4px}}
.sub{{margin:8px 0 0;opacity:.72;font-size:14px}}
.meta-bar{{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:14px;
  margin-top:22px;padding-top:18px;border-top:1px solid rgba(255,255,255,.12)}}
.meta-bar span{{display:block;font-size:10px;opacity:.5;text-transform:uppercase;letter-spacing:.08em}}
.meta-bar b{{font-size:13px;font-weight:700}}
.score-row{{display:flex;gap:28px;align-items:center;padding:28px;background:#fff;
  border-bottom:1px solid var(--line);flex-wrap:wrap}}
.ring{{width:120px;height:120px;border-radius:50%;border:10px solid var(--c);
  display:grid;place-content:center;background:#fff;flex:0 0 auto}}
.ring-n{{font-size:34px;font-weight:900;line-height:1;text-align:center}}
.ring-d{{font-size:12px;color:var(--muted);text-align:center}}
.score-copy{{flex:1;min-width:240px}}.score-copy h2{{margin:0 0 8px;font-size:22px}}
.score-copy p{{margin:0;color:#475569;font-size:14px}}
.pills{{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;padding:20px 28px}}
.pill{{background:#fff;border:1px solid var(--line);border-radius:14px;padding:14px;text-align:center}}
.pill-score{{font-size:24px;font-weight:900}}.pill-name{{font-size:11px;font-weight:700;margin-top:4px}}
.pill-status{{font-size:10px;font-weight:700;margin-top:2px}}
.eboxes{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;padding:0 28px 24px}}
.ebox{{border:1px solid;border-radius:14px;padding:14px}}.ebox-t{{font-size:12px;font-weight:800;margin-bottom:8px}}
.ebox ul{{margin:0;padding-left:16px;font-size:12px;color:#334155}}
.scope{{margin:0 28px 16px;background:#fff;border:1px solid var(--line);border-radius:18px;padding:16px 18px}}
.scope h3{{margin:0 0 4px;font-size:14px}}
.scope-note{{margin:0 0 10px;color:var(--muted);font-size:12px}}
.scope-list{{margin:0;padding-left:22px;display:grid;gap:4px;font-size:12px;color:#334155;
  word-break:break-all}}
.toc{{margin:0 28px 16px;background:#fff;border:1px solid var(--line);border-radius:18px;padding:16px 18px}}
.toc h3{{margin:0 0 10px;font-size:14px}}.toc-row{{display:flex;flex-wrap:wrap;gap:8px}}
.toc-a{{display:inline-block;padding:6px 10px;border-radius:999px;background:#F8FAFC;border:1px solid var(--line);
  font-size:11px;font-weight:700;color:var(--ink);text-decoration:none}}
.cat-card{{margin:16px 28px;background:#fff;border:1px solid var(--line);border-radius:18px;overflow:hidden}}
.cat-head{{display:flex;justify-content:space-between;gap:12px;align-items:center;
  padding:16px 20px;border-bottom:1px solid #F1F5F9}}
.cat-head h2{{margin:0;font-size:17px}}
.badge{{border-radius:999px;padding:5px 10px;font-size:11px;font-weight:800}}
.muted{{color:#94A3B8;font-size:13px}}
.present{{margin:6px 20px 14px;padding:14px;border-radius:12px;background:#F0FDF4;border:1px solid #BBF7D0}}
.present h3{{margin:0 0 9px;color:#15803D;font-size:12px}}
.present-list{{list-style:none;margin:0;padding:0;display:grid;gap:8px}}
.present-list li{{display:flex;gap:9px;font-size:12px}}.present-list b{{display:block}}
.present-list p{{margin:1px 0 0;color:#64748B}}.ok{{color:#15803D;font-weight:900}}
.cat-grid{{display:grid;grid-template-columns:1fr 1fr}}
.cat-grid>div{{padding:16px 20px}}.cat-grid>div:first-child{{border-right:1px solid #F1F5F9}}
.verified-h,.findings-h{{font-size:12px;margin:0 0 10px}}.verified-h{{color:#15803D}}.findings-h{{color:#B45309}}
.summary-list{{list-style:none;margin:0;padding:0;display:grid;gap:10px}}
.summary-list li{{display:flex;gap:9px;font-size:12px}}.summary-list b{{display:block}}
.summary-list p{{margin:2px 0 0;color:#64748B}}.warn{{color:#B45309;font-weight:900}}
.cwv{{padding:8px 20px 18px}}.cwv-note{{font-size:13px;color:#475569;margin:0 0 14px}}
.mgroup{{margin-bottom:14px}}.mgroup h3{{margin:0 0 8px;font-size:12px;letter-spacing:.06em}}
.mrow{{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px}}
.mcard{{background:#F8FAFC;border:1px solid var(--line);border-radius:12px;padding:12px;position:relative}}
.mdot{{width:8px;height:8px;border-radius:50%;position:absolute;top:12px;right:12px}}
.mlab{{font-size:11px;color:var(--muted);font-weight:700}}.mval{{font-size:22px;font-weight:900;margin:4px 0}}
.mst{{font-size:10px;font-weight:800;letter-spacing:.04em}}
.icard{{margin:14px 20px;background:#FAFBFC;border:1px solid var(--line);border-left:5px solid #DC2626;
  border-radius:14px;padding:16px 18px}}
.icard-h{{display:flex;justify-content:space-between;gap:10px;align-items:flex-start}}
.icard-h h3{{margin:0;font-size:15px}}.sev{{color:#fff;border-radius:999px;padding:3px 8px;font-size:10px;font-weight:800}}
.ibody{{margin:10px 0 6px;font-size:13px;color:#334155}}.imeta{{font-size:11px;color:var(--muted);margin:0 0 10px}}
.expand-all{{margin-top:10px;border:1px solid var(--line);background:#fff;border-radius:999px;
  padding:6px 12px;font-size:11px;font-weight:700;color:#334155;cursor:pointer}}
.expand-all:hover{{background:#F8FAFC}}
.dlbtn{{position:fixed;top:18px;right:18px;z-index:60;display:inline-flex;align-items:center;
  gap:7px;background:#0F172A;color:#fff;border:none;border-radius:10px;padding:10px 16px;
  font-size:13px;font-weight:700;cursor:pointer;box-shadow:0 6px 18px rgba(15,23,42,.32);
  font-family:inherit}}
.dlbtn:hover{{background:#1E293B}}
@media(max-width:720px){{.dlbtn{{top:auto;bottom:16px;right:16px}}}}
@media print{{
  /* A closed disclosure prints as nothing, so a printed or PDF'd report loses exactly the
     half it was written for - the URLs, the measurement and the fix. Paper has no toggle. */
  .expand-all{{display:none}}
  .dlbtn{{display:none}}
  .devbox>summary{{display:none}}
  .devbox>.devbody{{display:block!important}}
  .devbox{{background:#fff}}
}}
.devbox{{border:1px solid var(--line);border-radius:10px;background:#F8FAFC;margin:0 0 10px}}
.devbox>summary{{cursor:pointer;padding:9px 12px;font-size:12px;font-weight:700;
  color:#334155;list-style:none;user-select:none}}
.devbox>summary::-webkit-details-marker{{display:none}}
.devbox>summary::after{{content:"BC";float:right;font-size:9px;opacity:.5}}
.devbox[open]>summary::after{{content:"B2"}}
.devbox[open]>summary{{border-bottom:1px solid var(--line)}}
.devbody{{padding:10px 12px 12px;display:grid;gap:10px}}
.devrow>b{{display:block;font-size:10px;letter-spacing:.08em;text-transform:uppercase;
  color:var(--muted);margin-bottom:4px}}
.devrow>p{{margin:0;font-size:12px;color:#334155;word-break:break-word}}
.devurls{{margin:0;padding-left:20px;display:grid;gap:3px;font-size:12px;color:#334155;
  word-break:break-all}}
.iunverified{{margin:0 0 8px;font-size:12px;color:#92400E;background:#FFFBEB;
  border:1px solid #FDE68A;border-radius:8px;padding:8px 10px}}
.ifix{{font-size:13px;margin:0 0 10px}}.iimpact{{margin:0;font-size:12px;color:#1D4ED8;font-weight:700}}
.code-lab{{font-size:10px;letter-spacing:.08em;color:var(--muted);font-weight:800}}
.code-wrap{{margin:12px 0 10px;border:1px solid #1E293B;border-radius:12px;overflow:hidden}}
.code-head{{display:flex;justify-content:space-between;align-items:center;gap:10px;
  padding:8px 12px;background:#1E293B;border-bottom:1px solid #334155}}
.code-head .code-lab{{margin:0;color:#94A3B8}}
.copy-btn{{border:1px solid #475569;background:#0F172A;color:#E2E8F0;border-radius:8px;
  padding:4px 10px;font-size:10px;font-weight:700;cursor:pointer;white-space:nowrap}}
.copy-btn:hover{{background:#1E293B}}.copy-btn.copied{{background:#15803D;border-color:#15803D}}
.code{{background:#0F172A;color:#E2E8F0;border-radius:0;padding:14px;margin:0;
  overflow:auto;font-size:11px;line-height:1.5;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  white-space:pre-wrap;word-break:break-word}}
.cwv-status{{display:inline-flex;align-items:center;gap:8px;padding:8px 12px;border-radius:10px;
  border:1px solid;font-size:11px;font-weight:800;letter-spacing:.06em;margin-bottom:12px}}
.cwv-dot{{width:8px;height:8px;border-radius:50%;display:inline-block}}
.tbl-wrap{{overflow:auto;margin:8px 0 14px}}
.tbl-cap{{font-size:12px;color:var(--muted);margin:0 0 8px}}
table{{width:100%;border-collapse:collapse;font-size:12px}}
th,td{{border-bottom:1px solid #F1F5F9;text-align:left;padding:8px 6px;vertical-align:top}}
th{{color:var(--muted);font-size:10px;text-transform:uppercase;letter-spacing:.06em}}
.plan{{margin:0 28px 20px;background:#fff;border:1px solid var(--line);border-radius:18px;padding:18px 20px;scroll-margin-top:16px}}
.plan h2{{margin:0 0 12px;font-size:16px}}
.road-block{{margin:14px 0 18px}}.road-block h3{{margin:0 0 8px;font-size:13px}}
.road{{margin:0;padding-left:18px}}.road li{{margin:0 0 10px;font-size:13px}}
.road p{{margin:4px 0 0;color:var(--muted);font-size:12px}}
.tag{{display:inline-block;margin-left:8px;padding:2px 7px;border-radius:999px;background:#FEE2E2;
  color:#B91C1C;font-size:10px;font-weight:800;text-transform:uppercase}}
.fix-block{{margin:0 0 18px}}.fix-block h3{{margin:0 0 8px;font-size:14px}}
.foot{{padding:24px 28px 40px;text-align:center;color:#94A3B8;font-size:12px}}
.toc-a:hover{{background:#EFF6FF;border-color:#BFDBFE;color:#1D4ED8}}
.icard:last-child{{margin-bottom:18px}}
.cat-card{{scroll-margin-top:16px}}
tr:nth-child(even) td{{background:#FAFBFC}}
@media(max-width:720px){{.cat-grid{{grid-template-columns:1fr}}.cat-grid>div:first-child{{border-right:0;border-bottom:1px solid #F1F5F9}}.code-head{{flex-direction:column;align-items:flex-start}}}}
</style></head><body>
<button class="dlbtn" onclick="seoPrint()" title="Download or save as PDF">&#8681; Download PDF</button>
{body}
{_copy_script()}
<script>
/* Open every collapsed finding before printing. The print stylesheet already forces them
   open, but Chrome resolves <details> state before applying it on some pages, so a PDF
   could still come out missing the URLs and fixes - the half the report exists for. */
function seoPrint(){{
  document.querySelectorAll('details').forEach(function(d){{d.open=true;}});
  setTimeout(function(){{window.print();}}, 60);
}}
</script>
</body></html>"""
