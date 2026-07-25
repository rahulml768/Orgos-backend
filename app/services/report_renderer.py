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
_ACCENT = "#7C3AED"
_TIMELINE_ORDER = ["Today", "Tomorrow", "This week", "Next week", "Later"]


def _e(v: Any) -> str:
    return html.escape("" if v is None else str(v))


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
    detail = f'<div class="idetail">{_e(it.get("detail"))}</div>' if it.get("detail") else ""
    badge = _badge(it.get("status")) if it.get("status") else ""
    return (f'<div class="item"><span class="idot" style="background:{dot}"></span>'
            f'<div class="itxt"><div class="ilabel">{_e(it.get("label"))}</div>{detail}{extra}</div>{badge}</div>')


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
                     f'<div class="abody"><div class="atext">{_e(a.get("action"))}</div>'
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
            items += (f'<div class="tl-item"><div class="tl-text">{_e(a.get("action"))}</div>'
                      f'<span class="pri" style="color:{pcol};background:{pbg}">'
                      f'{_e((a.get("priority") or "medium").title())}</span></div>')
        groups += f'<div class="tl-group"><div class="tl-dot"></div><div class="tl-when">{_e(k)}</div>{items}</div>'
    return f'<section class="card"><h2>Roadmap</h2><div class="timeline">{groups}</div></section>'


def render_report_html(spec: dict) -> str:
    title = _e(spec.get("title") or "Report")
    subtitle = _e(spec.get("subtitle") or "")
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
        lis = "".join(f"<li>{_e(b)}</li>" for b in spec["summary"])
        summary_html = f'<section class="card"><h2>Summary</h2><ul class="sum">{lis}</ul></section>'

    sec_html = []
    for s in sections:
        head = f'{_e(s.get("icon") or "")} {_e(s.get("heading") or "Section")}'.strip()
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
            trs = "".join("<tr>" + "".join(f"<td>{_e(c)}</td>" for c in r) + "</tr>" for r in (t.get("rows") or []))
            body += f'<div class="tablewrap"><table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>'
        sec_html.append(f'<section class="card"><div class="sechead"><h2>{head}</h2>{badge}</div>{note}{body}</section>')

    plan_html = _timeline(spec["action_plan"]) if spec.get("action_plan") else ""
    footer = _e(spec.get("footer") or "Generated by Zavorik AI")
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
.mark{{width:30px;height:30px;border-radius:8px;background:#0D0D0D;display:flex;align-items:center;justify-content:center}}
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
.sum{{margin:0;padding-left:18px}}.sum li{{margin:5px 0;color:#3F3F46}}
.scorecard{{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:12px}}
.scard{{border:1px solid var(--line);border-radius:12px;padding:13px 15px;background:#FCFCFE}}
.scard-top{{display:flex;justify-content:space-between;align-items:baseline;margin-bottom:9px}}
.scard-label{{font-size:12.5px;font-weight:600;color:#3F3F46}}
.scard-val{{font-size:22px;font-weight:800}}.scard-val i{{font-size:11px;font-weight:600;color:#9AA0B3;font-style:normal}}
.sbar{{height:7px;background:#EEF0F3;border-radius:99px;overflow:hidden}}
.sbar-fill{{height:100%;border-radius:99px}}
.radar{{display:flex;justify-content:center;padding:6px 0}}
.badge{{display:inline-flex;align-items:center;gap:6px;font-size:11px;font-weight:700;padding:4px 10px;border-radius:999px;white-space:nowrap}}
.badge .dot{{width:6px;height:6px;border-radius:50%}}
.items{{display:flex;flex-direction:column;gap:2px;margin-top:12px}}
.item{{display:flex;align-items:flex-start;gap:11px;padding:11px 10px;border-radius:10px}}
.item:hover{{background:#FAFAFC}}
.idot{{width:8px;height:8px;border-radius:50%;margin-top:6px;flex:0 0 auto}}
.itxt{{flex:1;min-width:0}}.ilabel{{font-weight:600;font-size:13.5px}}
.idetail{{color:var(--muted);font-size:12.5px;margin-top:2px}}
.ba{{display:flex;align-items:stretch;gap:10px;margin:10px 0 4px}}
.ba-col{{flex:1;border:1px solid var(--line);border-radius:10px;padding:9px 12px;min-width:0}}
.ba-cur{{background:#FEF2F2}}.ba-rec{{background:#F0FDF4}}
.ba-h{{font-size:10.5px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;color:#9AA0B3;margin-bottom:3px}}
.ba-v{{font-size:12.5px;word-break:break-word}}.ba-arrow{{align-self:center;color:#C4C4CC;font-size:18px}}
.codewrap{{margin:10px 0 4px;border:1px solid #2A2A3A;border-radius:10px;overflow:hidden}}
.codebar{{display:flex;justify-content:space-between;align-items:center;background:#1E1E2E;color:#9AA0B3;
  font-size:11px;padding:6px 10px}}
.copy{{background:#33334A;color:#fff;border:none;border-radius:6px;padding:3px 10px;font-size:11px;cursor:pointer}}
.copy:hover{{background:var(--accent)}}
.code{{margin:0;background:#16161F;color:#E4E4EC;padding:12px 14px;overflow-x:auto;font-size:12px;
  font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;line-height:1.55}}
.chips{{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}}
.chip{{font-size:11px;color:#475569;background:#F1F5F9;border-radius:999px;padding:3px 9px}}.chip b{{font-weight:700}}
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
.tablewrap{{overflow-x:auto;margin-top:12px;border:1px solid var(--line);border-radius:12px}}
table{{border-collapse:collapse;width:100%;font-size:12.5px}}
th{{background:#F7F7FB;text-align:left;padding:9px 12px;font-weight:700;color:#3F3F46;border-bottom:1px solid var(--line);white-space:nowrap}}
td{{padding:9px 12px;border-bottom:1px solid #F2F2F6;vertical-align:top}}tr:last-child td{{border-bottom:none}}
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
.dlbtn{{position:fixed;top:18px;right:18px;z-index:50;display:inline-flex;align-items:center;gap:7px;
  background:var(--accent);color:#fff;border:none;border-radius:10px;padding:10px 16px;font-size:13px;
  font-weight:700;cursor:pointer;box-shadow:0 6px 18px rgba(124,58,237,.38);font-family:inherit}}
.dlbtn:hover{{background:#6D28D9}}
@media(max-width:560px){{.headrow{{flex-direction:column;align-items:flex-start}}h1{{font-size:22px}}
  .brow{{grid-template-columns:90px 1fr 48px}}.dlbtn{{top:auto;bottom:16px;right:16px}}}}
@media print{{body{{background:#fff}}.card{{box-shadow:none;break-inside:avoid}}.copy{{display:none}}.dlbtn{{display:none}}}}
</style></head>
<body>
<button class="dlbtn" onclick="window.print()" title="Download or save as PDF">&#8681; Download PDF</button>
<div class="wrap">
  <div class="hero">
    <div class="brand"><span class="mark"><svg width="17" height="17" viewBox="0 0 24 24" fill="none">
      <path d="M5.5 6.5H18.5L5.5 17.5H18.5" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="5.5" cy="6.5" r="1.9" fill="#fff"/><circle cx="18.5" cy="6.5" r="1.9" fill="#fff"/>
      <circle cx="5.5" cy="17.5" r="1.9" fill="#fff"/><circle cx="18.5" cy="17.5" r="2.3" fill="#A78BFA"/>
    </svg></span><b>Zavorik AI</b></div>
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
