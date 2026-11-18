"""
Renders a structured report spec into a self-contained, styled HTML report - the
"agency deliverable" surface EVERY agent can produce (SEO audits, marketing
reports, competitor dossiers, ...). One renderer, so every report looks like one
product: an overall score, a multi-metric scorecard, a radar chart, sectioned
cards with status badges, tables + bar charts, before/after blocks, ready-to-paste
code, and a prioritised action plan / timeline.

Everything below the required `title` + `sections` is OPTIONAL - an agent that
passes only sections still gets a clean report, so adding capabilities here never
breaks an existing caller. All agent-provided text is HTML-escaped at render time:
the report is a file a human opens in a browser, so untrusted model output must
never become live markup.

Spec (all optional except title + sections):
{
  "title": str, "subtitle": str,
  "score": int(0-100), "score_label": str,          # overall score ring
  "scores": [{"label": str, "value": int, "max": 100}],   # scorecard grid + radar
  "radar": {"axes": [{"label","value"}], "max": 100},     # explicit radar (else auto from scores>=3)
  "summary": [str],
  "sections": [{
     "heading", "icon", "status": "pass|warning|issue|info", "note",
     "items": [{"label","status","detail",
                "current","recommended",              # before/after
                "code","code_lang",                   # ready-to-paste snippet
                "impact","effort","fix_time"}],        # labelled estimates (honest)
     "table": {"headers":[str], "rows":[[str]]},
     "chart": {"type":"bar", "data":[{"label","value"}], "unit": str},
  }],
  "action_plan": [{"priority":"high|medium|low", "action", "impact", "effort",
                   "when": "Today|Tomorrow|This week|Next week|Later"}],
  "footer": str,
}
"""

from __future__ import annotations

import html
import math
import re
from datetime import datetime, timezone
from typing import Any

# status -> (label, dot colour, soft bg, text colour)
_STATUS = {
    "pass":    ("Pass",    "#16A34A", "#F0FDF4", "#15803D"),
    "warning": ("Warning", "#D97706", "#FFFBEB", "#B45309"),
    "issue":   ("Issue",   "#DC2626", "#FEF2F2", "#B91C1C"),
    "info":    ("Info",    "#475569", "#F1F5F9", "#334155"),
}
_PRIORITY = {
    "high":   ("#DC2626", "#FEF2F2"),
    "medium": ("#D97706", "#FFFBEB"),
    "low":    ("#475569", "#F1F5F9"),
}
# confidence -> (label, dot colour, soft bg, text colour) - a research claim's trust level.
_CONFIDENCE = {
    "high":   ("High confidence",   "#16A34A", "#F0FDF4", "#15803D"),
    "medium": ("Medium confidence", "#D97706", "#FFFBEB", "#B45309"),
    "low":    ("Low confidence",    "#DC2626", "#FEF2F2", "#B91C1C"),
}
# a source's origin relative to the subject - shown on every clickable source pill.
_ORIGIN = {
    "official":    ("Official",    "#2563EB"),
    "third_party": ("Third-party", "#475569"),
    # Our own earlier report. It used to render as "Third-party", which read as independent
    # corroboration for something we had merely said before - so a claim we got wrong once
    # came back confirmed, by us, at high confidence, every run after.
    "prior_work":  ("Our earlier report", "#B45309"),
    "inferred":    ("Inferred",    "#9333EA"),
}
_ACCENT = "#7C3AED"
_TIMELINE_ORDER = ["Today", "Tomorrow", "This week", "Next week", "Later"]

# Shared CSS for the "sourced claim" primitives (_render_item, badges, source pills,
# conflict callouts, tables) - used by both render_report_html (audit/scorecard style)
# and render_dossier_html (narrative/magazine style), so a claim looks identical
# wherever it's rendered. No Python interpolation inside - safe to drop into either
# renderer's <style> block as-is; relies on each renderer defining --accent/--line/--muted.
_ITEM_CSS = """
.badge{display:inline-flex;align-items:center;gap:6px;font-size:11px;font-weight:700;padding:4px 10px;border-radius:999px;white-space:nowrap}
.badge .dot{width:6px;height:6px;border-radius:50%}
.ibadges{display:flex;flex-direction:column;align-items:flex-end;gap:6px;flex:0 0 auto}
.sources{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.srclink{display:inline-flex;align-items:center;gap:5px;font-size:11.5px;font-weight:600;color:#334155;
  background:#F1F5F9;border:1px solid var(--line);border-radius:999px;padding:4px 10px 4px 8px;
  text-decoration:none;max-width:100%}
.srclink:hover{background:#E2E8F0}
.srclink-plain{cursor:default;opacity:.75}
.srclink i{font-style:normal;color:#9AA0B3;font-weight:600;margin-left:2px}
.odot{width:6px;height:6px;border-radius:50%;flex:0 0 auto}
.inote{font-size:12.5px;color:var(--muted);margin-top:8px;line-height:1.5}
.inote b{color:#3F3F46;font-weight:700}
.conflict{margin-top:10px;border:1px solid #FDE68A;background:#FFFBEB;border-radius:10px;padding:10px 12px}
.conflict-h{font-size:11.5px;font-weight:800;color:#B45309;text-transform:uppercase;letter-spacing:.4px;margin-bottom:4px}
.conflict-note{font-size:12.5px;color:#78350F;margin-bottom:6px}
.items{display:flex;flex-direction:column;gap:2px;margin-top:12px}
.item{display:flex;align-items:flex-start;gap:11px;padding:11px 10px;border-radius:10px}
.item:hover{background:#FAFAFC}
.idot{width:8px;height:8px;border-radius:50%;margin-top:6px;flex:0 0 auto}
.itxt{flex:1;min-width:0}.ilabel{font-weight:600;font-size:13.5px}
.idetail{color:var(--muted);font-size:12.5px;margin-top:2px}
.ba{display:flex;align-items:stretch;gap:10px;margin:10px 0 4px}
.ba-col{flex:1;border:1px solid var(--line);border-radius:10px;padding:9px 12px;min-width:0}
.ba-cur{background:#FEF2F2}.ba-rec{background:#F0FDF4}
.ba-h{font-size:10.5px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;color:#9AA0B3;margin-bottom:3px}
.ba-v{font-size:12.5px;word-break:break-word}.ba-arrow{align-self:center;color:#C4C4CC;font-size:18px}
.codewrap{margin:10px 0 4px;border:1px solid #2A2A3A;border-radius:10px;overflow:hidden}
.codebar{display:flex;justify-content:space-between;align-items:center;background:#1E1E2E;color:#9AA0B3;
  font-size:11px;padding:6px 10px}
.copy{background:#33334A;color:#fff;border:none;border-radius:6px;padding:3px 10px;font-size:11px;cursor:pointer}
.copy:hover{background:var(--accent)}
.code{margin:0;background:#16161F;color:#E4E4EC;padding:12px 14px;overflow-x:auto;font-size:12px;
  font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;line-height:1.55}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.chip{font-size:11px;color:#475569;background:#F1F5F9;border-radius:999px;padding:3px 9px}.chip b{font-weight:700}
.tablewrap{overflow-x:auto;margin-top:12px;border:1px solid var(--line);border-radius:12px}
table{border-collapse:collapse;width:100%;font-size:12.5px}
th{background:#F7F7FB;text-align:left;padding:9px 12px;font-weight:700;color:#3F3F46;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:9px 12px;border-bottom:1px solid #F2F2F6;vertical-align:top}tr:last-child td{border-bottom:none}
.sum{margin:0;padding-left:18px}.sum li{margin:5px 0;color:#3F3F46}
"""



#: The Agentra mark (the folded triangle), 64px, inline so a downloaded report shows it offline.
_AGENTRA_MARK = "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"

def _e(v: Any) -> str:
    return html.escape("" if v is None else str(v))


#: The markers a language model reaches for without being asked. Applied AFTER escaping,
#: so the input is already inert text and these can only ever produce the tags below.
_MD_LINK = re.compile(r"\[([^\]\n]{1,120})\]\((https?://[^\s)]{1,400})\)")
_MD_BOLD = re.compile(r"\*\*([^*\n]{1,300}?)\*\*")
_MD_CODE = re.compile(r"`([^`\n]{1,200}?)`")
_MD_ITALIC = re.compile(r"(?<![\w*])[*_]([^*_\n]{1,200}?)[*_](?![\w*])")


def _rich(v: Any) -> str:
    """Escaped text, with the few markdown markers a model writes turned into HTML.

    Reports are assembled from prose an LLM wrote, and an LLM writes `**Tracking**` whether
    or not anyone asked it to. Every one of those markers used to survive escaping and land
    in the styled report exactly as typed, so the founder opened an agency-grade page with
    literal asterisks in it - which reads as broken software, and casts doubt on the
    numbers printed beside them.

    Escaping happens FIRST and is never undone: by the time these patterns run, any HTML in
    the model's output is already inert text, so the only tags this can create are the four
    it writes itself, and links are held to the same http(s) rule as everywhere else.
    Anything unmatched is left exactly as it was - a lone asterisk inside a keyword stays a
    lone asterisk.
    """
    out = _e(v)
    out = _MD_LINK.sub(
        lambda m: (f'<a href="{m.group(2)}" target="_blank" rel="noopener noreferrer">'
                   f'{m.group(1)}</a>'), out)
    out = _MD_BOLD.sub(r"<strong>\1</strong>", out)
    out = _MD_CODE.sub(r"<code>\1</code>", out)
    out = _MD_ITALIC.sub(r"<em>\1</em>", out)
    return out


def _safe_url(u: Any) -> str | None:
    """Only http(s) URLs become live links - a hallucinated javascript:/data: URL from
    model output must never reach an href."""
    if not isinstance(u, str):
        return None
    u = u.strip()
    return u if u.startswith("http://") or u.startswith("https://") else None


def _confidence_badge(level: str | None) -> str:
    row = _CONFIDENCE.get((level or "").lower().strip())
    if not row:
        return ""
    label, dot, bg, fg = row
    return (f'<span class="badge" style="background:{bg};color:{fg}">'
            f'<span class="dot" style="background:{dot}"></span>{_e(label)}</span>')


def _source_pill(s: dict) -> str:
    label = _e(s.get("label") or s.get("url") or "Source")
    origin_label, dot = _ORIGIN.get((s.get("origin") or "third_party").lower().strip(), _ORIGIN["third_party"])
    body = f'<span class="odot" style="background:{dot}"></span>{label}<i>{_e(origin_label)}</i>'
    url = _safe_url(s.get("url"))
    if url:
        return f'<a class="srclink" href="{_e(url)}" target="_blank" rel="noopener noreferrer">{body}</a>'
    return f'<span class="srclink srclink-plain">{body}</span>'


def _source_links(sources: list | None) -> str:
    pills = "".join(_source_pill(s) for s in (sources or []) if isinstance(s, dict) and (s.get("label") or s.get("url")))
    return f'<div class="sources">{pills}</div>' if pills else ""


def _evidence_panel(sources: list | None) -> str:
    """The quote behind a claim, collapsed until asked for. A source pill proves a URL was
    cited; this proves the URL actually SAYS it - the difference between a citation and a
    checkable claim, without turning every finding into a wall of text."""
    quoted = [s for s in (sources or [])
              if isinstance(s, dict) and str(s.get("excerpt") or "").strip()]
    if not quoted:
        return ""
    blocks = ""
    for s in quoted:
        url = _safe_url(s.get("url"))
        where = (f'<a href="{_e(url)}" target="_blank" rel="noopener noreferrer">'
                 f'{_e(s.get("label") or url)}</a>' if url else _e(s.get("label") or "source"))
        blocks += (f'<figure class="quote"><blockquote>{_e(s["excerpt"])}</blockquote>'
                   f'<figcaption>&mdash; {where}</figcaption></figure>')
    n = len(quoted)
    return (f'<details class="evpanel"><summary>Show the source '
            f'{"quote" if n == 1 else "quotes"} ({n})</summary>{blocks}</details>')


def _note_block(label: str, text: Any) -> str:
    if not text:
        return ""
    return f'<div class="inote"><b>{_e(label)}:</b> {_rich(text)}</div>'


def _conflict_block(conflicts: list | None, note: Any) -> str:
    conflicts = [c for c in (conflicts or []) if isinstance(c, dict) and (c.get("label") or c.get("url"))]
    if not conflicts and not note:
        return ""
    head = "Conflicting source" + ("s" if len(conflicts) > 1 else "")
    note_html = f'<div class="conflict-note">{_e(note)}</div>' if note else ""
    pills = "".join(_source_pill(c) for c in conflicts)
    pills_html = f'<div class="sources">{pills}</div>' if pills else ""
    return (f'<div class="conflict"><div class="conflict-h">&#9888; {_e(head)}</div>'
            f'{note_html}{pills_html}</div>')


def _status(v: str | None) -> tuple:
    return _STATUS.get((v or "").lower().strip(), _STATUS["info"])


def _badge(status: str | None) -> str:
    label, dot, bg, fg = _status(status)
    return (f'<span class="badge" style="background:{bg};color:{fg}">'
            f'<span class="dot" style="background:{dot}"></span>{_e(label)}</span>')


def _score_colour(score: int) -> str:
    if score >= 90: return "#16A34A"
    if score >= 75: return "#65A30D"
    if score >= 60: return "#D97706"
    if score >= 40: return "#EA580C"
    return "#DC2626"


def _grade(score: int) -> str:
    return ("A" if score >= 90 else "B" if score >= 75 else "C" if score >= 60
            else "D" if score >= 40 else "F")


def _score_ring(score: int, label: str) -> str:
    col = _score_colour(score)
    circ = 2 * math.pi * 52
    off = circ * (1 - score / 100)
    return f"""
    <div class="score">
      <svg width="128" height="128" viewBox="0 0 128 128">
        <circle cx="64" cy="64" r="52" fill="none" stroke="#EAE7F2" stroke-width="10"/>
        <circle cx="64" cy="64" r="52" fill="none" stroke="{col}" stroke-width="10"
                stroke-linecap="round" stroke-dasharray="{circ:.1f}" stroke-dashoffset="{off:.1f}"
                transform="rotate(-90 64 64)"/>
        <text x="64" y="60" text-anchor="middle" font-size="30" font-weight="800" fill="#111318">{int(score)}</text>
        <text x="64" y="82" text-anchor="middle" font-size="12" fill="#676879">/ 100</text>
      </svg>
      <div class="score-meta"><div class="grade" style="color:{col}">Grade {_grade(int(score))}</div>
      <div class="score-label">{_e(label)}</div></div>
    </div>"""


def _scorecard(scores: list[dict]) -> str:
    """A Semrush-style grid of named scores, each with a progress bar coloured by value."""
    cards = ""
    for s in scores:
        try:
            val = max(0, min(100, int(s.get("value"))))
        except (TypeError, ValueError):
            continue
        col = _score_colour(val)
        cards += (f'<div class="scard"><div class="scard-top"><span class="scard-label">{_e(s.get("label"))}</span>'
                  f'<span class="scard-val" style="color:{col}">{val}<i>/100</i></span></div>'
                  f'<div class="sbar"><div class="sbar-fill" style="width:{val}%;background:{col}"></div></div></div>')
    return f'<section class="card"><h2>Scorecard</h2><div class="scorecard">{cards}</div></section>' if cards else ""


def _radar(axes: list[dict], mx: int = 100) -> str:
    """SVG radar chart from >=3 axes (pure SVG, no libs). Wide viewBox + short labels so
    the axis captions never clip at the edges (the earlier version cut them off)."""
    pts = [(str(a.get("label"))[:15], max(0, min(mx, int(a.get("value") or 0)))) for a in axes if a.get("label")]
    n = len(pts)
    if n < 3:
        return ""
    W, H = 360, 300
    cx, cy, R = 180, 150, 96
    rings = ""
    for f in (0.25, 0.5, 0.75, 1.0):
        poly = " ".join(f"{cx + R*f*math.cos(-math.pi/2 + i*2*math.pi/n):.1f},"
                        f"{cy + R*f*math.sin(-math.pi/2 + i*2*math.pi/n):.1f}" for i in range(n))
        rings += f'<polygon points="{poly}" fill="none" stroke="#EAE7F2" stroke-width="1"/>'
    spokes = labels = ""
    poly_pts = []
    for i, (lbl, val) in enumerate(pts):
        ang = -math.pi/2 + i*2*math.pi/n
        ex, ey = cx + R*math.cos(ang), cy + R*math.sin(ang)
        spokes += f'<line x1="{cx}" y1="{cy}" x2="{ex:.1f}" y2="{ey:.1f}" stroke="#EAE7F2" stroke-width="1"/>'
        vr = R * (val/mx)
        poly_pts.append(f"{cx + vr*math.cos(ang):.1f},{cy + vr*math.sin(ang):.1f}")
        lx, ly = cx + (R+14)*math.cos(ang), cy + (R+14)*math.sin(ang)
        anchor = "middle" if abs(math.cos(ang)) < 0.35 else ("start" if math.cos(ang) > 0 else "end")
        labels += (f'<text x="{lx:.1f}" y="{ly:.1f}" text-anchor="{anchor}" font-size="10.5" '
                   f'fill="#676879" dominant-baseline="middle">{_e(lbl)} '
                   f'<tspan font-weight="700" fill="#111318">{val}</tspan></text>')
    shape = " ".join(poly_pts)
    dots = "".join(f'<circle cx="{p.split(",")[0]}" cy="{p.split(",")[1]}" r="3" fill="{_ACCENT}"/>' for p in poly_pts)
    return f"""<section class="card"><h2>Profile</h2><div class="radar">
      <svg width="{W}" height="{H}" viewBox="0 0 {W} {H}" style="max-width:100%">
        {rings}{spokes}
        <polygon points="{shape}" fill="{_ACCENT}22" stroke="{_ACCENT}" stroke-width="2"/>
        {dots}{labels}
      </svg></div></section>"""


def _donut(data: list[dict]) -> str:
    """SVG donut (pie) chart with a legend. Colours cycle a fixed palette."""
    palette = ["#7C3AED", "#16A34A", "#2563EB", "#D97706", "#DC2626", "#0891B2", "#9333EA", "#65A30D"]
    rows = [(d.get("label"), max(0.0, float(d.get("value") or 0))) for d in data if d.get("label")]
    total = sum(v for _, v in rows)
    if total <= 0:
        return ""
    cx = cy = 90
    r = 66
    circ = 2 * math.pi * r
    off = 0.0
    arcs = legend = ""
    for i, (lbl, v) in enumerate(rows):
        col = palette[i % len(palette)]
        frac = v / total
        seg = circ * frac
        arcs += (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{col}" stroke-width="26" '
                 f'stroke-dasharray="{seg:.2f} {circ - seg:.2f}" stroke-dashoffset="{-off:.2f}" '
                 f'transform="rotate(-90 {cx} {cy})"/>')
        off += seg
        legend += (f'<li><span class="pdot" style="background:{col}"></span>'
                   f'<span class="plabel">{_e(lbl)}</span><span class="pval">{_e(round(v, 2))} '
                   f'<i>({round(frac*100)}%)</i></span></li>')
    return (f'<div class="pie"><svg width="180" height="180" viewBox="0 0 180 180">{arcs}'
            f'<text x="{cx}" y="{cy+5}" text-anchor="middle" font-size="18" font-weight="800" '
            f'fill="#111318">{_e(round(total, 2))}</text></svg><ul class="plegend">{legend}</ul></div>')


def _bar_chart(data: list[dict], unit: str = "") -> str:
    rows = [(d.get("label"), float(d.get("value") or 0)) for d in data if d.get("label")]
    if not rows:
        return ""
    mx = max((v for _, v in rows), default=1) or 1
    bars = ""
    for lbl, v in rows:
        w = max(2, round(v/mx*100))
        bars += (f'<div class="brow"><span class="blabel">{_e(lbl)}</span>'
                 f'<div class="btrack"><div class="bfill" style="width:{w}%"></div></div>'
                 f'<span class="bval">{_e(round(v, 2))}{_e(unit)}</span></div>')
    return f'<div class="barchart">{bars}</div>'


def _code_block(code: str, lang: str = "") -> str:
    lang = _e(lang) or "code"
    return (f'<div class="codewrap"><div class="codebar"><span>{lang}</span>'
            f'<button type="button" class="copy" onclick="zcopy(this)">Copy</button></div>'
            f'<pre class="code"><code>{_e(code)}</code></pre></div>')


def _before_after(current: Any, recommended: Any) -> str:
    return ('<div class="ba">'
            f'<div class="ba-col ba-cur"><div class="ba-h">Current</div><div class="ba-v">{_e(current)}</div></div>'
            '<div class="ba-arrow">→</div>'
            f'<div class="ba-col ba-rec"><div class="ba-h">Recommended</div><div class="ba-v">{_e(recommended)}</div></div>'
            '</div>')


def _est_chips(it: dict) -> str:
    """Honest, clearly-labelled estimate chips - impact/effort/fix-time. Never a fake
    precise traffic % presented as fact; these are directional labels only."""
    chips = ""
    for key, pre in (("impact", "Impact"), ("effort", "Difficulty"), ("fix_time", "Est. fix")):
        if it.get(key):
            chips += f'<span class="chip"><b>{pre}:</b> {_e(it[key])}</span>'
    return f'<div class="chips">{chips}</div>' if chips else ""


def _render_item(it: dict) -> str:
    _, dot, _, _ = _status(it.get("status"))
    extra = ""
    if it.get("current") is not None and it.get("recommended") is not None:
        extra += _before_after(it["current"], it["recommended"])
    if it.get("code"):
        extra += _code_block(it["code"], it.get("code_lang") or "")
    extra += _est_chips(it)
    sources = it.get("sources") or ([it["source"]] if it.get("source") else [])
    extra += _source_links(sources)
    extra += _evidence_panel(sources)
    extra += _note_block("Why we believe this", it.get("why"))
    extra += _note_block("So what", it.get("implication"))
    extra += _conflict_block(it.get("conflicts"), it.get("conflict_note"))
    detail = f'<div class="idetail">{_rich(it.get("detail"))}</div>' if it.get("detail") else ""
    badge_parts = [b for b in (
        _badge(it.get("status")) if it.get("status") else "",
        _confidence_badge(it.get("confidence")),
    ) if b]
    badges = f'<div class="ibadges">{"".join(badge_parts)}</div>' if badge_parts else ""
    return (f'<div class="item"><span class="idot" style="background:{dot}"></span>'
            f'<div class="itxt"><div class="ilabel">{_rich(it.get("label"))}</div>{detail}{extra}</div>{badges}</div>')


def _timeline(actions: list[dict]) -> str:
    """Group actions into a Today/Tomorrow/This week/... vertical timeline when they carry
    a `when`; otherwise fall back to a numbered priority list."""
    if not any(a.get("when") for a in actions):
        rows = ""
        for i, a in enumerate(actions, 1):
            pcol, pbg = _PRIORITY.get((a.get("priority") or "medium").lower(), _PRIORITY["medium"])
            meta = " · ".join(x for x in [f'Impact: {_e(a["impact"])}' if a.get("impact") else "",
                                          f'Effort: {_e(a["effort"])}' if a.get("effort") else ""] if x)
            rows += (f'<div class="action"><span class="anum">{i}</span>'
                     f'<div class="abody"><div class="atext">{_rich(a.get("action"))}</div>'
                     + (f'<div class="ameta">{meta}</div>' if meta else "")
                     + f'</div><span class="pri" style="color:{pcol};background:{pbg}">'
                     f'{_e((a.get("priority") or "medium").title())}</span></div>')
        return f'<section class="card"><h2>Priority action plan</h2><div class="plan">{rows}</div></section>'

    buckets: dict[str, list] = {}
    for a in actions:
        buckets.setdefault(a.get("when") or "Later", []).append(a)
    keys = [k for k in _TIMELINE_ORDER if k in buckets] + [k for k in buckets if k not in _TIMELINE_ORDER]
    groups = ""
    for k in keys:
        items = ""
        for a in buckets[k]:
            pcol, pbg = _PRIORITY.get((a.get("priority") or "medium").lower(), _PRIORITY["medium"])
            items += (f'<div class="tl-item"><div class="tl-text">{_rich(a.get("action"))}</div>'
                      f'<span class="pri" style="color:{pcol};background:{pbg}">'
                      f'{_e((a.get("priority") or "medium").title())}</span></div>')
        groups += f'<div class="tl-group"><div class="tl-dot"></div><div class="tl-when">{_e(k)}</div>{items}</div>'
    return f'<section class="card"><h2>Roadmap</h2><div class="timeline">{groups}</div></section>'


def render_report_html(spec: dict) -> str:
    title = _e(spec.get("title") or "Report")
    subtitle = _rich(spec.get("subtitle") or "")
    sections = spec.get("sections") or []

    counts = {"pass": 0, "warning": 0, "issue": 0}
    for s in sections:
        for it in (s.get("items") or []):
            k = (it.get("status") or "info").lower()
            if k in counts:
                counts[k] += 1

    score_html = _score_ring(int(spec["score"]), spec.get("score_label") or "Overall score") \
        if isinstance(spec.get("score"), (int, float)) else ""
    # Hero KPI strip: explicit `stats` (e.g. an analytics report's headline numbers) win;
    # otherwise fall back to the audit pass/warning/issue tally.
    if spec.get("stats"):
        cells = "".join(
            f'<div class="stat"><span class="n">{_e(str(s.get("value")))}</span>'
            f'<span class="l">{_e(str(s.get("label") or ""))}</span></div>'
            for s in spec["stats"][:5])
        dash = f'<div class="dash">{cells}</div>'
    elif any(counts.values()):
        dash = (f'<div class="dash">'
                f'<div class="stat"><span class="n" style="color:#16A34A">{counts["pass"]}</span><span class="l">Passing</span></div>'
                f'<div class="stat"><span class="n" style="color:#D97706">{counts["warning"]}</span><span class="l">Warnings</span></div>'
                f'<div class="stat"><span class="n" style="color:#DC2626">{counts["issue"]}</span><span class="l">Issues</span></div>'
                f'</div>')
    else:
        dash = ""

    scorecard_html = _scorecard(spec["scores"]) if spec.get("scores") else ""
    # Radar: explicit, else auto-built from the scorecard when it has >=3 metrics.
    if spec.get("radar") and spec["radar"].get("axes"):
        radar_html = _radar(spec["radar"]["axes"], int(spec["radar"].get("max") or 100))
    elif spec.get("scores") and len([s for s in spec["scores"] if s.get("value") is not None]) >= 3:
        radar_html = _radar([{"label": s.get("label"), "value": s.get("value")} for s in spec["scores"]])
    else:
        radar_html = ""

    summary_html = ""
    if spec.get("summary"):
        lis = "".join(f"<li>{_rich(b)}</li>" for b in spec["summary"])
        summary_html = f'<section class="card"><h2>Summary</h2><ul class="sum">{lis}</ul></section>'

    sec_html = []
    for s in sections:
        head = f'{_e(s.get("icon") or "")} {_rich(s.get("heading") or "Section")}'.strip()
        badge = _badge(s.get("status")) if s.get("status") else ""
        note = f'<p class="note">{_e(s.get("note"))}</p>' if s.get("note") else ""
        body = ""
        if s.get("items"):
            body += '<div class="items">' + "".join(_render_item(it) for it in s["items"]) + "</div>"
        ch = s.get("chart")
        if ch and ch.get("data"):
            body += _donut(ch["data"]) if ch.get("type") == "pie" else _bar_chart(ch["data"], ch.get("unit") or "")
        t = s.get("table")
        if t and t.get("headers"):
            th = "".join(f"<th>{_e(h)}</th>" for h in t["headers"])
            trs = "".join("<tr>" + "".join(f"<td>{_rich(c)}</td>" for c in r) + "</tr>" for r in (t.get("rows") or []))
            body += f'<div class="tablewrap"><table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>'
        sec_html.append(f'<section class="card"><div class="sechead"><h2>{head}</h2>{badge}</div>{note}{body}</section>')

    plan_html = _timeline(spec["action_plan"]) if spec.get("action_plan") else ""
    footer = _rich(spec.get("footer") or "Generated by Agentra")
    ts = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<meta name="robots" content="noindex"/>
<title>{title}</title>
<link rel="preconnect" href="https://fonts.googleapis.com"/>
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin/>
<link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet"/>
<style>
:root{{--accent:{_ACCENT};--ink:#111318;--muted:#676879;--line:#ECECF0;--bg:#F6F6F9}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font-size:14px;line-height:1.6;
  font-family:"Plus Jakarta Sans",-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
  -webkit-font-smoothing:antialiased}}
.wrap{{max-width:940px;margin:0 auto;padding:32px 20px 64px}}
.hero{{background:linear-gradient(135deg,#1b1830,#221a3d 60%,#0f0d1a);color:#fff;border-radius:20px;
  padding:30px 32px;margin-bottom:18px;position:relative;overflow:hidden}}
.hero:after{{content:"";position:absolute;inset:0 0 auto auto;width:50%;height:100%;
  background:radial-gradient(120% 140% at 100% 0,rgba(139,92,246,.28),transparent 60%)}}
.brand{{display:flex;align-items:center;gap:9px;margin-bottom:18px;position:relative}}
.mark{{width:30px;height:30px;border-radius:8px;background:#fff;display:flex;align-items:center;justify-content:center}}
.brand b{{font-size:14px;font-weight:800;letter-spacing:-.3px}}
h1{{font-size:26px;font-weight:800;letter-spacing:-.6px;margin:0 0 4px;position:relative}}
.sub{{color:rgba(255,255,255,.55);font-size:13.5px;position:relative}}
.headrow{{display:flex;flex-wrap:wrap;gap:22px;align-items:center;justify-content:space-between;margin-top:22px;position:relative}}
.score{{display:flex;align-items:center;gap:16px;background:#fff;border-radius:16px;padding:14px 18px}}
.score-meta .grade{{font-size:15px;font-weight:800}}.score-label{{font-size:12px;color:var(--muted)}}
.dash{{display:flex;gap:26px}}.stat{{display:flex;flex-direction:column}}
.stat .n{{font-size:26px;font-weight:800;line-height:1}}
.stat .l{{font-size:11px;color:rgba(255,255,255,.5);text-transform:uppercase;letter-spacing:.6px;margin-top:3px}}
.card{{background:#fff;border:1px solid var(--line);border-radius:16px;padding:22px 24px;margin-bottom:16px;box-shadow:0 1px 2px rgba(16,24,40,.04)}}
.sechead{{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:4px}}
h2{{font-size:16px;font-weight:800;letter-spacing:-.2px;margin:0 0 12px}}.sechead h2{{margin:0}}
.note{{color:var(--muted);font-size:13px;margin:6px 0 14px}}
.scorecard{{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:12px}}
.scard{{border:1px solid var(--line);border-radius:12px;padding:13px 15px;background:#FCFCFE}}
.scard-top{{display:flex;justify-content:space-between;align-items:baseline;margin-bottom:9px}}
.scard-label{{font-size:12.5px;font-weight:600;color:#3F3F46}}
.scard-val{{font-size:22px;font-weight:800}}.scard-val i{{font-size:11px;font-weight:600;color:#9AA0B3;font-style:normal}}
.sbar{{height:7px;background:#EEF0F3;border-radius:99px;overflow:hidden}}
.sbar-fill{{height:100%;border-radius:99px}}
.radar{{display:flex;justify-content:center;padding:6px 0}}
{_ITEM_CSS}
.pie{{display:flex;align-items:center;gap:22px;flex-wrap:wrap;margin-top:12px}}
.plegend{{list-style:none;margin:0;padding:0;flex:1;min-width:180px}}
.plegend li{{display:flex;align-items:center;gap:9px;font-size:12.5px;padding:3px 0}}
.pdot{{width:10px;height:10px;border-radius:3px;flex:0 0 auto}}
.plabel{{flex:1;min-width:0;color:#3F3F46;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.pval{{font-weight:700;color:#111318}}.pval i{{font-weight:500;color:#9AA0B3;font-style:normal}}
.barchart{{margin-top:14px;display:flex;flex-direction:column;gap:9px}}
.brow{{display:grid;grid-template-columns:120px 1fr 56px;align-items:center;gap:10px}}
.blabel{{font-size:12.5px;color:#3F3F46;truncate;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}}
.btrack{{height:9px;background:#EEF0F3;border-radius:99px;overflow:hidden}}
.bfill{{height:100%;background:linear-gradient(90deg,{_ACCENT},#A78BFA);border-radius:99px}}
.bval{{font-size:12px;font-weight:700;text-align:right;font-variant-numeric:tabular-nums}}
.plan{{display:flex;flex-direction:column;gap:8px;margin-top:12px}}
.action{{display:flex;align-items:flex-start;gap:12px;padding:12px 14px;border:1px solid var(--line);border-radius:12px;background:#FCFCFE}}
.anum{{width:22px;height:22px;border-radius:50%;background:var(--accent);color:#fff;font-size:11px;font-weight:800;
  display:flex;align-items:center;justify-content:center;flex:0 0 auto;margin-top:1px}}
.abody{{flex:1;min-width:0}}.atext{{font-weight:600;font-size:13.5px}}.ameta{{color:var(--muted);font-size:12px;margin-top:3px}}
.pri{{font-size:11px;font-weight:700;padding:3px 9px;border-radius:999px;white-space:nowrap}}
.timeline{{margin-top:14px;padding-left:6px}}
.tl-group{{position:relative;padding:0 0 18px 22px;border-left:2px solid var(--line)}}
.tl-group:last-child{{border-left-color:transparent}}
.tl-dot{{position:absolute;left:-7px;top:2px;width:12px;height:12px;border-radius:50%;background:var(--accent);border:2px solid #fff}}
.tl-when{{font-size:12px;font-weight:800;text-transform:uppercase;letter-spacing:.5px;color:var(--accent);margin-bottom:8px}}
.tl-item{{display:flex;justify-content:space-between;gap:10px;align-items:center;background:#FCFCFE;border:1px solid var(--line);
  border-radius:10px;padding:9px 12px;margin-bottom:6px}}
.tl-text{{font-size:13px;font-weight:500}}
.foot{{text-align:center;color:#9AA0B3;font-size:12px;margin-top:26px}}
.dlbtn{{position:relative;z-index:5;display:flex;margin:16px 18px -4px auto;align-items:center;gap:7px;
  background:var(--accent);color:#fff;border:none;border-radius:10px;padding:10px 16px;font-size:13px;
  font-weight:700;cursor:pointer;box-shadow:0 6px 18px rgba(124,58,237,.38);font-family:inherit}}
.dlbtn:hover{{background:#6D28D9}}
@media(max-width:560px){{.headrow{{flex-direction:column;align-items:flex-start}}h1{{font-size:22px}}
  .brow{{grid-template-columns:90px 1fr 48px}}.dlbtn{{margin:12px 12px 0 auto}}}}
@media print{{body{{background:#fff}}.card{{box-shadow:none;break-inside:avoid}}.copy{{display:none}}.dlbtn{{display:none}}}}
</style></head>
<body>
<button class="dlbtn" onclick="window.print()" title="Download or save as PDF">&#8681; Download PDF</button>
<div class="wrap">
  <div class="hero">
    <div class="brand"><span class="mark"><img src="data:image/png;base64,{_AGENTRA_MARK}" alt="" width="20" height="20"></span><b>Agentra</b></div>
    <h1>{title}</h1>
    <div class="sub">{subtitle}{' · ' if subtitle else ''}{ts}</div>
    <div class="headrow">{score_html}{dash}</div>
  </div>
  {scorecard_html}
  {radar_html}
  {summary_html}
  {''.join(sec_html)}
  {plan_html}
  <div class="foot">{footer} · {ts}</div>
</div>
<script>function zcopy(b){{try{{var c=b.parentElement.nextElementSibling.innerText;
navigator.clipboard.writeText(c);b.textContent='Copied';setTimeout(function(){{b.textContent='Copy'}},1400);}}catch(e){{}}}}</script>
</body></html>
"""


# ── Dossier renderer: colourful, magazine-style, for research deliverables ──────
#
# render_report_html above is a scorecard/checklist (an audit passes or fails a
# check). A competitor dossier, research brief, claim check or comparison is a
# narrative of sourced claims - a different content shape, so it gets its own
# denser, more colourful layout: a numbered section nav, a bold stat strip on the
# hero, and every section colour-coded (accent) rather than status-coded. It reuses
# every sourcing primitive above (_render_item, badges, source pills, conflicts)
# so a claim looks identical wherever it appears.

# accent -> (line colour, soft bg, text colour) - one per section "kind"
_ACCENTS = {
    "violet": ("#7C3AED", "#F5F3FF", "#6D28D9"),
    "amber":  ("#D97706", "#FFFBEB", "#B45309"),
    "green":  ("#16A34A", "#F0FDF4", "#15803D"),
    "red":    ("#DC2626", "#FEF2F2", "#B91C1C"),
    "blue":   ("#2563EB", "#EFF6FF", "#1D4ED8"),
    "slate":  ("#475569", "#F1F5F9", "#334155"),
    "teal":   ("#0D9488", "#F0FDFA", "#0F766E"),
}


def _slug_id(text: str, fallback: str = "section") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:50] or fallback


def _tag_pill(text: str, accent: str) -> str:
    col, bg, fg = _ACCENTS.get(accent, _ACCENTS["slate"])
    return f'<span class="dtag" style="background:{bg};color:{fg};border-color:{col}66">{_e(text)}</span>'


def _score_rows(scores: list) -> str:
    """Our 0-10 read per dimension. Labelled an assessment, and each row carries its
    rationale - a bare bar chart of numbers reads as measured data, which these are not."""
    rows = ""
    for s in scores or []:
        if not isinstance(s, dict) or not s.get("dimension"):
            continue
        try:
            val = max(0.0, min(10.0, float(s.get("score"))))
        except (TypeError, ValueError):
            continue
        col = "#16A34A" if val >= 7.5 else "#D97706" if val >= 5 else "#DC2626"
        num = f"{val:g}"
        rationale = (f'<div class="scorewhy">{_e(s["rationale"])}</div>'
                     if s.get("rationale") else "")
        rows += (
            f'<div class="scorerow"><span class="scorelbl">{_e(s["dimension"])}</span>'
            f'<div class="scoretrack"><div class="scorefill" style="width:{val * 10}%;'
            f'background:{col}"></div></div>'
            f'<span class="scoreval" style="color:{col}">{num}<i>/10</i></span></div>{rationale}'
        )
    if not rows:
        return ""
    return (f'<div class="note">Our assessment, not a measured metric - each score says what '
            f'it is based on.</div><div class="scores">{rows}</div>')


def _comparison_grid(rows: list, competitor: str) -> str:
    """The feature grid a founder scans. Verdicts get a glyph so yes/no/partial read at a
    glance; anything else (including "not on file") stays as plain text."""
    rows = [r for r in (rows or []) if isinstance(r, dict) and r.get("feature")]
    if not rows:
        return ""
    others = []
    for r in rows:
        for o in (r.get("others") or []):
            name = str(o).split(":")[0].strip()
            if name and name not in others:
                others.append(name)

    def cell(v: Any) -> str:
        t = str(v or "").strip()
        low = t.lower()
        if low in ("yes", "y", "true", "✅"):
            return '<span class="vy">&#10003; Yes</span>'
        if low in ("no", "n", "false", "❌"):
            return '<span class="vn">&#10007; No</span>'
        if low.startswith("partial") or low in ("some", "limited"):
            return '<span class="vp">~ Partial</span>'
        return _e(t) or "&mdash;"

    head = "".join(f"<th>{_e(n)}</th>" for n in others)
    body = ""
    for r in rows:
        omap = {str(o).split(":")[0].strip(): str(o).split(":", 1)[1].strip() if ":" in str(o) else ""
                for o in (r.get("others") or [])}
        cells = "".join(f"<td>{cell(omap.get(n))}</td>" for n in others)
        note = f'<div class="cnote">{_e(r["note"])}</div>' if r.get("note") else ""
        body += (f'<tr><td><b>{_e(r["feature"])}</b>{note}</td>'
                 f'<td>{cell(r.get("us"))}</td><td>{cell(r.get("competitor"))}</td>{cells}</tr>')
    return (f'<div class="tablewrap"><table><thead><tr><th>Capability</th><th>Us</th>'
            f'<th>{_e(competitor) or "Them"}</th>{head}</tr></thead><tbody>{body}</tbody>'
            f'</table></div>')


def _event_timeline(events: list) -> str:
    """Their trajectory by period. Sources render as the same clickable pills used on a
    finding, so a dated claim is checkable like any other."""
    events = [e for e in (events or []) if isinstance(e, dict) and (e.get("event") or e.get("period"))]
    if not events:
        return ""
    items = ""
    for e in events:
        detail = f'<div class="evdetail">{_e(e["detail"])}</div>' if e.get("detail") else ""
        items += (f'<div class="evitem"><div class="evdot"></div>'
                  f'<div class="evperiod">{_e(e.get("period"))}</div>'
                  f'<div class="evbody"><div class="evtitle">{_e(e.get("event"))}</div>'
                  f'{detail}{_source_links(e.get("sources"))}</div></div>')
    return f'<div class="evtimeline">{items}</div>'


_HORIZONS = ("0-30 days", "30-60 days", "60-90 days")


def _action_plan(actions: list) -> str:
    """The 90-day plan, grouped by horizon in calendar order so it reads as a sequence."""
    actions = [a for a in (actions or []) if isinstance(a, dict) and a.get("action")]
    if not actions:
        return ""

    def bucket(a: dict) -> str:
        """Match on the NUMBERS in the horizon, so "0-30 days", "first 30 days", "Days 0-30"
        and "month 1" all land in the same group without needing a phrase list."""
        nums = re.findall(r"\d+", str(a.get("horizon") or ""))
        if nums:
            end = max(int(n) for n in nums)
            if end <= 30:
                return _HORIZONS[0]
            if end <= 60:
                return _HORIZONS[1]
            if end <= 90:
                return _HORIZONS[2]
        return str(a.get("horizon") or "").strip() or "Later"

    groups: dict[str, list[dict]] = {}
    for a in actions:
        groups.setdefault(bucket(a), []).append(a)
    order = [h for h in _HORIZONS if h in groups] + [k for k in groups if k not in _HORIZONS]

    out = ""
    for h in order:
        rows = ""
        for a in groups[h]:
            why = f'<div class="acwhy">{_e(a["rationale"])}</div>' if a.get("rationale") else ""
            rows += f'<div class="acitem"><div class="actext">{_e(a["action"])}</div>{why}</div>'
        out += (f'<div class="acgroup"><div class="acdot"></div>'
                f'<div class="achorizon">{_e(h)}</div>{rows}</div>')
    return f'<div class="acplan">{out}</div>'


def _alerts(alerts: list) -> str:
    """What changed since the last dossier. Rendered at the top because a founder who has
    read this competitor before only needs the delta."""
    alerts = [a for a in (alerts or []) if isinstance(a, dict) and a.get("headline")]
    if not alerts:
        return ""
    # "New" and "Gone" state that something happened at the company. Only a changed VALUE
    # is known to be that; the other two say what the two runs found, and a run that did
    # not reach the pricing page reported six plans "Gone", while Site Explorer - shipped
    # over a decade ago - was announced as "New". The labels say which kind each one is.
    tone = {"new": ("#16A34A", "First seen"), "removed": ("#DC2626", "Not found"),
            "changed": ("#D97706", "Changed")}
    rows = ""
    for a in alerts:
        col, lbl = tone.get(str(a.get("kind") or "changed").lower(), tone["changed"])
        where = f'<span class="alwhere">{_e(a["section"])}</span>' if a.get("section") else ""
        detail = f'<div class="aldetail">{_e(a["detail"])}</div>' if a.get("detail") else ""
        rows += (f'<div class="alitem"><span class="alkind" style="background:{col}">{lbl}</span>'
                 f'<div class="albody"><div class="altext">{_e(a["headline"])}{where}</div>'
                 f'{detail}{_source_links(a.get("sources"))}</div></div>')
    changed = sum(1 for a in alerts if str(a.get("kind") or "").lower() == "changed")
    other = len(alerts) - changed
    parts = []
    if changed:
        parts.append(f'{changed} confirmed change{"" if changed == 1 else "s"}')
    if other:
        parts.append(f'{other} difference{"" if other == 1 else "s"} in what this run found')
    return (f'<section class="alerts"><div class="alhead">&#128276; '
            f'{" · ".join(parts)} vs the last dossier</div>{rows}</section>')


def _takeaways(points: list) -> str:
    """The "so what". Deliberately the loudest block on the page - it is the part a founder
    reads if they read nothing else."""
    points = [p for p in (points or []) if str(p or "").strip()]
    if not points:
        # Rendering nothing let a dossier ship its facts with every conclusion missing and
        # no sign anything had failed - it read as a finished report that simply had little
        # to say. The absence is the finding here, so it is stated.
        return ('<section class="takeaways"><div class="tkhead">&#9889; Key takeaways</div>'
                '<ul class="tklist"><li>The assessment pass did not complete for this run, '
                'so this report carries the researched facts but no conclusions, scores or '
                'plan. The findings below are unaffected. Re-run to get the analysis.</li>'
                '</ul></section>')
    lis = "".join(f"<li>{_e(p)}</li>" for p in points)
    return (f'<section class="takeaways"><div class="tkhead">&#9889; Key takeaways</div>'
            f'<ul class="tklist">{lis}</ul></section>')


def _dossier_hero(spec: dict) -> str:
    badge = _e(spec.get("badge") or "Research Report")
    title = _e(spec.get("title") or "Report")
    subtitle = _rich(spec.get("subtitle") or "")
    ts = datetime.now(timezone.utc).strftime("%d %b %Y")
    stats = [s for s in (spec.get("stats") or []) if s.get("label")]
    stat_html = "".join(
        f'<div class="dstat"><span class="dval">{_e(s.get("value"))}</span>'
        f'<span class="dlbl">{_e(s.get("label"))}</span></div>' for s in stats
    )
    stats_row = f'<div class="dstats">{stat_html}</div>' if stat_html else ""
    return (
        '<div class="dhero"><div class="dherobg"></div><div class="dherobg2"></div>'
        f'<div class="dbadge">{badge}</div>'
        f'<h1>{title}</h1>'
        f'<div class="dsub">{subtitle}{" &middot; " if subtitle else ""}{ts}</div>'
        f'{stats_row}</div>'
    )


def _dossier_nav(sections: list[dict]) -> str:
    if len(sections) < 2:
        return ""
    links = "".join(
        f'<a href="#{_slug_id(s.get("heading"), f"section-{i}")}">'
        f'<span class="navnum">{i:02d}</span>{_e(s.get("heading") or "")}</a>'
        for i, s in enumerate(sections, 1)
    )
    return f'<nav class="dnav">{links}</nav>'


def _dossier_section(s: dict, idx: int) -> str:
    heading = s.get("heading") or f"Section {idx}"
    sid = _slug_id(heading, f"section-{idx}")
    col, bg, fg = _ACCENTS.get(s.get("accent") or "violet", _ACCENTS["violet"])
    icon = _e(s.get("icon") or "")
    note = f'<p class="note">{_e(s["note"])}</p>' if s.get("note") else ""
    badge = _badge(s.get("status")) if s.get("status") else ""
    body = ""
    if s.get("tags"):
        body += '<div class="dtags">' + "".join(_tag_pill(t, s.get("accent") or "violet") for t in s["tags"]) + '</div>'
    if s.get("items"):
        body += '<div class="items">' + "".join(_render_item(it) for it in s["items"]) + "</div>"
    if s.get("scores"):
        body += _score_rows(s["scores"])
    if s.get("comparison"):
        body += _comparison_grid(s["comparison"], s.get("competitor") or "")
    if s.get("events"):
        body += _event_timeline(s["events"])
    if s.get("actions"):
        body += _action_plan(s["actions"])
    t = s.get("table")
    if t and t.get("headers"):
        th = "".join(f"<th>{_e(h)}</th>" for h in t["headers"])
        trs = "".join("<tr>" + "".join(f"<td>{_rich(c)}</td>" for c in r) + "</tr>" for r in (t.get("rows") or []))
        body += f'<div class="tablewrap"><table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>'
    return (
        f'<section class="dcard" id="{sid}" style="border-left-color:{col}">'
        f'<div class="sechead"><div class="dsechead-l"><span class="dicon" style="background:{bg};color:{fg}">{icon}</span>'
        f'<h2>{_e(heading)}</h2></div>{badge}</div>{note}{body}</section>'
    )


def render_dossier_html(spec: dict) -> str:
    title = _e(spec.get("title") or "Report")
    sections = spec.get("sections") or []

    summary_html = ""
    if spec.get("summary"):
        lis = "".join(f"<li>{_rich(b)}</li>" for b in spec["summary"])
        col, bg, fg = _ACCENTS["violet"]
        summary_html = (f'<section class="dcard" style="border-left-color:{col}">'
                         f'<div class="sechead"><div class="dsechead-l">'
                         f'<span class="dicon" style="background:{bg};color:{fg}">&#128221;</span>'
                         f'<h2>Summary</h2></div></div><ul class="sum">{lis}</ul></section>')

    nav_html = _dossier_nav(sections)
    sections_html = "".join(_dossier_section(s, i) for i, s in enumerate(sections, 1))
    footer = _rich(spec.get("footer") or "Generated by Agentra")
    ts = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<meta name="robots" content="noindex"/>
<title>{title}</title>
<link rel="preconnect" href="https://fonts.googleapis.com"/>
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin/>
<link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet"/>
<style>
:root{{--accent:{_ACCENT};--gold:#FBBF24;--ink:#111318;--muted:#676879;--line:#ECECF0;--bg:#F7F6FB}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font-size:14px;line-height:1.6;
  font-family:"Plus Jakarta Sans",-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
  -webkit-font-smoothing:antialiased}}
.dwrap{{max-width:1000px;margin:0 auto;padding:32px 20px 64px}}
.dhero{{background:linear-gradient(135deg,#1c1233 0%,#3b1876 35%,#7c2ed6 70%,#c026d3 100%);
  color:#fff;border-radius:22px;padding:36px 36px 30px;margin-bottom:18px;position:relative;overflow:hidden;
  box-shadow:0 20px 40px -12px rgba(88,28,135,.35)}}
.dherobg{{content:"";position:absolute;top:-60%;right:-8%;width:480px;height:480px;border-radius:50%;
  background:radial-gradient(circle,rgba(251,191,36,.20),transparent 65%)}}
.dherobg2{{content:"";position:absolute;bottom:-70%;left:-6%;width:420px;height:420px;border-radius:50%;
  background:radial-gradient(circle,rgba(255,255,255,.10),transparent 65%)}}
.dbadge{{display:inline-block;background:rgba(255,255,255,.14);border:1px solid rgba(255,255,255,.28);
  color:#fff;font-size:11px;font-weight:700;letter-spacing:1.5px;text-transform:uppercase;
  padding:5px 13px;border-radius:20px;margin-bottom:16px;position:relative}}
.dhero h1{{font-size:32px;font-weight:800;letter-spacing:-.6px;margin:0 0 6px;position:relative}}
.dsub{{color:rgba(255,255,255,.68);font-size:13.5px;position:relative}}
.dstats{{display:flex;gap:28px;flex-wrap:wrap;margin-top:24px;position:relative}}
.dstat{{display:flex;flex-direction:column}}
.dstat .dval{{font-size:26px;font-weight:800;line-height:1;color:var(--gold)}}
.dstat .dlbl{{font-size:11px;color:rgba(255,255,255,.62);text-transform:uppercase;letter-spacing:.8px;margin-top:4px}}
.dnav{{display:flex;gap:4px;overflow-x:auto;background:#fff;border:1px solid var(--line);border-radius:14px;
  padding:6px;margin-bottom:18px;position:sticky;top:12px;z-index:10;box-shadow:0 1px 2px rgba(16,24,40,.04)}}
.dnav a{{display:flex;align-items:center;gap:7px;color:#3F3F46;text-decoration:none;font-size:12.5px;
  font-weight:700;padding:8px 14px;white-space:nowrap;border-radius:9px;transition:background .15s}}
.dnav a:hover{{background:var(--bg)}}
.navnum{{font-size:10.5px;font-weight:800;color:#fff;background:var(--accent);border-radius:6px;
  padding:2px 6px;letter-spacing:.3px}}
.dcard{{background:#fff;border:1px solid var(--line);border-left:4px solid var(--accent);border-radius:16px;
  padding:22px 26px;margin-bottom:16px;box-shadow:0 1px 2px rgba(16,24,40,.04)}}
.sechead{{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:4px}}
.dsechead-l{{display:flex;align-items:center;gap:12px}}
.dicon{{width:34px;height:34px;border-radius:10px;display:flex;align-items:center;justify-content:center;
  font-size:16px;flex-shrink:0}}
h2{{font-size:16px;font-weight:800;letter-spacing:-.2px;margin:0}}
.note{{color:var(--muted);font-size:13px;margin:10px 0 4px}}
.dtags{{display:flex;flex-wrap:wrap;gap:8px;margin-top:14px}}
.dtag{{display:inline-flex;align-items:center;font-size:12px;font-weight:700;padding:6px 13px;
  border-radius:20px;border:1px solid}}
/* Key takeaways - the loudest block on the page, read even if nothing else is. */
.takeaways{{background:linear-gradient(135deg,#1c1233,#3b1876 60%,#7c2ed6);color:#fff;
  border-radius:16px;padding:20px 24px;margin-bottom:16px;box-shadow:0 10px 24px -10px rgba(88,28,135,.4)}}
.tkhead{{font-size:12px;font-weight:800;letter-spacing:1.2px;text-transform:uppercase;
  color:var(--gold);margin-bottom:10px}}
.tklist{{margin:0;padding-left:20px}}
.tklist li{{margin:6px 0;font-size:14px;font-weight:500;color:rgba(255,255,255,.94)}}
/* Our 0-10 read per dimension. */
.scores{{display:flex;flex-direction:column;gap:4px;margin-top:12px}}
.scorerow{{display:grid;grid-template-columns:150px 1fr 56px;align-items:center;gap:12px}}
.scorelbl{{font-size:13px;font-weight:600;color:#3F3F46}}
.scoretrack{{height:9px;background:#EEF0F3;border-radius:99px;overflow:hidden}}
.scorefill{{height:100%;border-radius:99px}}
.scoreval{{font-size:15px;font-weight:800;text-align:right;font-variant-numeric:tabular-nums}}
.scoreval i{{font-size:10.5px;font-weight:600;color:#9AA0B3;font-style:normal}}
.scorewhy{{font-size:12px;color:var(--muted);margin:0 0 10px 162px;line-height:1.5}}
/* Feature comparison grid. */
.vy{{color:#15803D;font-weight:700;white-space:nowrap}}
.vn{{color:#B91C1C;font-weight:700;white-space:nowrap}}
.vp{{color:#B45309;font-weight:700;white-space:nowrap}}
.cnote{{font-size:11.5px;color:var(--muted);font-weight:400;margin-top:2px}}
/* Competitor trajectory. */
.evtimeline{{margin-top:14px;padding-left:4px}}
.evitem{{position:relative;display:grid;grid-template-columns:92px 1fr;gap:14px;
  padding:0 0 16px 18px;border-left:2px solid var(--line)}}
.evitem:last-child{{border-left-color:transparent;padding-bottom:0}}
.evdot{{position:absolute;left:-7px;top:4px;width:12px;height:12px;border-radius:50%;
  background:var(--accent);border:2px solid #fff}}
.evperiod{{font-size:12px;font-weight:800;color:var(--accent);text-transform:uppercase;
  letter-spacing:.5px;padding-top:1px}}
.evtitle{{font-size:13.5px;font-weight:600}}
.evdetail{{font-size:12.5px;color:var(--muted);margin-top:2px}}
/* What changed since the last dossier - the delta a returning reader wants first. */
.alerts{{background:#fff;border:1px solid #FDE68A;border-left:4px solid var(--gold);
  border-radius:14px;padding:16px 20px;margin-bottom:16px}}
.alhead{{font-size:12px;font-weight:800;letter-spacing:.8px;text-transform:uppercase;
  color:#B45309;margin-bottom:10px}}
.alitem{{display:flex;align-items:flex-start;gap:10px;padding:7px 0}}
.alkind{{flex:0 0 auto;font-size:10px;font-weight:800;color:#fff;text-transform:uppercase;
  letter-spacing:.5px;padding:3px 8px;border-radius:6px;margin-top:1px}}
.albody{{flex:1;min-width:0}}
.altext{{font-size:13.5px;font-weight:600}}
.alwhere{{font-size:11px;font-weight:600;color:var(--muted);margin-left:8px}}
.aldetail{{font-size:12.5px;color:var(--muted);margin-top:2px}}
/* The 90-day plan, by horizon. */
.acplan{{margin-top:14px;padding-left:4px}}
.acgroup{{position:relative;padding:0 0 16px 20px;border-left:2px solid var(--line)}}
.acgroup:last-child{{border-left-color:transparent;padding-bottom:0}}
.acdot{{position:absolute;left:-7px;top:3px;width:12px;height:12px;border-radius:50%;
  background:var(--accent);border:2px solid #fff}}
.achorizon{{font-size:12px;font-weight:800;text-transform:uppercase;letter-spacing:.6px;
  color:var(--accent);margin-bottom:8px}}
.acitem{{background:#FCFCFE;border:1px solid var(--line);border-radius:10px;
  padding:10px 13px;margin-bottom:7px}}
.actext{{font-size:13.5px;font-weight:600}}
.acwhy{{font-size:12.5px;color:var(--muted);margin-top:3px}}
/* Evidence panel - the quote behind a claim, collapsed until asked for. */
.evpanel{{margin-top:8px}}
.evpanel summary{{cursor:pointer;font-size:11.5px;font-weight:700;color:var(--accent);
  list-style:none;display:inline-flex;align-items:center;gap:5px}}
.evpanel summary::-webkit-details-marker{{display:none}}
.evpanel summary::before{{content:"\\201C\\201D";font-weight:800;font-size:13px}}
.evpanel summary:hover{{text-decoration:underline}}
.quote{{margin:8px 0 0;border-left:3px solid var(--line);padding:2px 0 2px 12px}}
.quote blockquote{{margin:0;font-size:12.5px;color:#3F3F46;line-height:1.55;font-style:italic}}
.quote figcaption{{font-size:11.5px;color:var(--muted);margin-top:4px}}
.quote figcaption a{{color:var(--accent);text-decoration:none}}
.quote figcaption a:hover{{text-decoration:underline}}
{_ITEM_CSS}
.foot{{text-align:center;color:#9AA0B3;font-size:12px;margin-top:26px}}
.dlbtn{{position:relative;z-index:5;display:flex;margin:16px 18px -4px auto;align-items:center;gap:7px;
  background:var(--accent);color:#fff;border:none;border-radius:10px;padding:10px 16px;font-size:13px;
  font-weight:700;cursor:pointer;box-shadow:0 6px 18px rgba(124,58,237,.38);font-family:inherit}}
.dlbtn:hover{{background:#6D28D9}}
@media(max-width:560px){{.dhero h1{{font-size:24px}}.dstats{{gap:18px}}.dlbtn{{margin:12px 12px 0 auto}}
  .dnav{{position:static}}
  .scorerow{{grid-template-columns:104px 1fr 48px;gap:8px}}.scorewhy{{margin-left:0}}
  .evitem{{grid-template-columns:1fr;gap:2px}}}}
@media print{{body{{background:#fff}}.dcard{{box-shadow:none;break-inside:avoid}}.copy{{display:none}}
  .dlbtn{{display:none}}.dnav{{position:static}}
  .takeaways{{break-inside:avoid;-webkit-print-color-adjust:exact;print-color-adjust:exact}}}}
</style></head>
<body>
<button class="dlbtn" onclick="window.print()" title="Download or save as PDF">&#8681; Download PDF</button>
<div class="dwrap">
  {_dossier_hero(spec)}
  {nav_html}
  {_alerts(spec.get("alerts"))}
  {_takeaways(spec.get("takeaways"))}
  {summary_html}
  {sections_html}
  <div class="foot">{footer} &middot; {ts}</div>
</div>
<script>function zcopy(b){{try{{var c=b.parentElement.nextElementSibling.innerText;
navigator.clipboard.writeText(c);b.textContent='Copied';setTimeout(function(){{b.textContent='Copy'}},1400);}}catch(e){{}}}}</script>
</body></html>
"""
