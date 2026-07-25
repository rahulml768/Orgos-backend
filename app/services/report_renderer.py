"""
Renders a structured report spec into a self-contained, styled HTML report -
the "agency deliverable" surface every agent can produce (SEO audits, marketing
reports, competitor dossiers, etc.). One renderer, so every report looks like one
product: a score header, sectioned cards, status badges, tables, and a priority
action plan.

All agent-provided text is HTML-escaped at render time - the report is a file a
human opens in a browser, so untrusted model output must never become live markup.

Spec shape (all fields optional except title + sections):
{
  "title": str,
  "subtitle": str,
  "score": int (0-100),           # optional overall score -> ring + grade
  "score_label": str,             # optional label under the score
  "summary": [str, ...],          # executive-summary bullets
  "sections": [{
     "heading": str,
     "icon": str,                 # emoji, optional
     "status": "pass|warning|issue|info",   # optional section-level badge
     "note": str,                 # optional intro line
     "items": [{"label": str, "status": "pass|warning|issue|info", "detail": str}],
     "table": {"headers": [str], "rows": [[str]]},
  }],
  "action_plan": [{"priority": "high|medium|low", "action": str,
                   "impact": str, "effort": str}],
  "footer": str,
}
"""

from __future__ import annotations

import html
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


def _e(v: Any) -> str:
    return html.escape("" if v is None else str(v))


def _status(v: str | None) -> tuple:
    return _STATUS.get((v or "").lower().strip(), _STATUS["info"])


def _badge(status: str | None) -> str:
    label, dot, bg, fg = _status(status)
    return (f'<span class="badge" style="background:{bg};color:{fg}">'
            f'<span class="dot" style="background:{dot}"></span>{_e(label)}</span>')


def _score_grade(score: int) -> tuple[str, str]:
    if score >= 90: return "A", "#16A34A"
    if score >= 75: return "B", "#65A30D"
    if score >= 60: return "C", "#D97706"
    if score >= 40: return "D", "#EA580C"
    return "F", "#DC2626"


def render_report_html(spec: dict) -> str:
    title = _e(spec.get("title") or "Report")
    subtitle = _e(spec.get("subtitle") or "")
    sections = spec.get("sections") or []

    # ── Count statuses across all items for the header dashboard ──
    counts = {"pass": 0, "warning": 0, "issue": 0}
    for s in sections:
        for it in (s.get("items") or []):
            k = (it.get("status") or "info").lower()
            if k in counts:
                counts[k] += 1

    # ── Score ring (SVG) ──
    score_html = ""
    if isinstance(spec.get("score"), (int, float)):
        score = max(0, min(100, int(spec["score"])))
        grade, gcol = _score_grade(score)
        label = _e(spec.get("score_label") or "Overall score")
        circ = 2 * 3.14159 * 52
        off = circ * (1 - score / 100)
        score_html = f"""
        <div class="score">
          <svg width="128" height="128" viewBox="0 0 128 128">
            <circle cx="64" cy="64" r="52" fill="none" stroke="#EAE7F2" stroke-width="10"/>
            <circle cx="64" cy="64" r="52" fill="none" stroke="{gcol}" stroke-width="10"
                    stroke-linecap="round" stroke-dasharray="{circ:.1f}" stroke-dashoffset="{off:.1f}"
                    transform="rotate(-90 64 64)"/>
            <text x="64" y="60" text-anchor="middle" font-size="30" font-weight="800" fill="#111318">{score}</text>
            <text x="64" y="82" text-anchor="middle" font-size="12" fill="#676879">/ 100</text>
          </svg>
          <div class="score-meta">
            <div class="grade" style="color:{gcol}">Grade {grade}</div>
            <div class="score-label">{label}</div>
          </div>
        </div>"""

    dash = f"""
      <div class="dash">
        <div class="stat"><span class="n" style="color:#16A34A">{counts['pass']}</span><span class="l">Passing</span></div>
        <div class="stat"><span class="n" style="color:#D97706">{counts['warning']}</span><span class="l">Warnings</span></div>
        <div class="stat"><span class="n" style="color:#DC2626">{counts['issue']}</span><span class="l">Issues</span></div>
      </div>""" if any(counts.values()) else ""

    # ── Executive summary ──
    summary_html = ""
    if spec.get("summary"):
        lis = "".join(f"<li>{_e(b)}</li>" for b in spec["summary"])
        summary_html = f'<section class="card"><h2>Summary</h2><ul class="sum">{lis}</ul></section>'

    # ── Sections ──
    sec_html = []
    for s in sections:
        head = f'{_e(s.get("icon") or "")} {_e(s.get("heading") or "Section")}'.strip()
        badge = _badge(s.get("status")) if s.get("status") else ""
        note = f'<p class="note">{_e(s.get("note"))}</p>' if s.get("note") else ""
        body = ""
        # items list
        if s.get("items"):
            rows = ""
            for it in s["items"]:
                _, dot, _, _ = _status(it.get("status"))
                rows += (f'<div class="item"><span class="idot" style="background:{dot}"></span>'
                         f'<div class="itxt"><div class="ilabel">{_e(it.get("label"))}</div>'
                         + (f'<div class="idetail">{_e(it.get("detail"))}</div>' if it.get("detail") else "")
                         + f'</div>{_badge(it.get("status")) if it.get("status") else ""}</div>')
            body += f'<div class="items">{rows}</div>'
        # table
        t = s.get("table")
        if t and t.get("headers"):
            th = "".join(f"<th>{_e(h)}</th>" for h in t["headers"])
            trs = ""
            for r in (t.get("rows") or []):
                tds = "".join(f"<td>{_e(c)}</td>" for c in r)
                trs += f"<tr>{tds}</tr>"
            body += f'<div class="tablewrap"><table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>'
        sec_html.append(
            f'<section class="card"><div class="sechead"><h2>{head}</h2>{badge}</div>{note}{body}</section>')

    # ── Priority action plan ──
    plan_html = ""
    if spec.get("action_plan"):
        rows = ""
        for i, a in enumerate(spec["action_plan"], 1):
            pcol, pbg = _PRIORITY.get((a.get("priority") or "medium").lower(), _PRIORITY["medium"])
            meta = " · ".join(
                x for x in [f'Impact: {_e(a["impact"])}' if a.get("impact") else "",
                            f'Effort: {_e(a["effort"])}' if a.get("effort") else ""] if x)
            rows += (f'<div class="action"><span class="anum">{i}</span>'
                     f'<div class="abody"><div class="atext">{_e(a.get("action"))}</div>'
                     + (f'<div class="ameta">{meta}</div>' if meta else "")
                     + f'</div><span class="pri" style="color:{pcol};background:{pbg}">'
                     f'{_e((a.get("priority") or "medium").title())}</span></div>')
        plan_html = f'<section class="card"><h2>Priority action plan</h2><div class="plan">{rows}</div></section>'

    footer = _e(spec.get("footer") or "Generated by Zavorik AI")
    ts = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<meta name="robots" content="noindex"/>
<title>{title}</title>
<style>
:root{{--accent:{_ACCENT};--ink:#111318;--muted:#676879;--line:#ECECF0;--bg:#F6F6F9}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);
  font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
  -webkit-font-smoothing:antialiased}}
.wrap{{max-width:920px;margin:0 auto;padding:32px 20px 64px}}
.hero{{background:linear-gradient(135deg,#1b1830,#221a3d 60%,#0f0d1a);color:#fff;
  border-radius:20px;padding:30px 32px;margin-bottom:22px;position:relative;overflow:hidden}}
.hero:after{{content:"";position:absolute;inset:0 0 auto auto;width:50%;height:100%;
  background:radial-gradient(120% 140% at 100% 0,rgba(139,92,246,.28),transparent 60%)}}
.brand{{display:flex;align-items:center;gap:9px;margin-bottom:18px;position:relative}}
.mark{{width:30px;height:30px;border-radius:8px;background:#0D0D0D;display:flex;align-items:center;justify-content:center}}
.brand b{{font-size:14px;font-weight:800;letter-spacing:-.3px}}
h1{{font-size:26px;font-weight:800;letter-spacing:-.6px;margin:0 0 4px;position:relative}}
.sub{{color:rgba(255,255,255,.55);font-size:13.5px;position:relative}}
.headrow{{display:flex;flex-wrap:wrap;gap:22px;align-items:center;justify-content:space-between;
  margin-top:22px;position:relative}}
.score{{display:flex;align-items:center;gap:16px;background:#fff;border-radius:16px;padding:14px 18px}}
.score-meta .grade{{font-size:15px;font-weight:800}}
.score-label{{font-size:12px;color:var(--muted)}}
.dash{{display:flex;gap:26px}}
.stat{{display:flex;flex-direction:column}}
.stat .n{{font-size:26px;font-weight:800;line-height:1}}
.stat .l{{font-size:11px;color:rgba(255,255,255,.5);text-transform:uppercase;letter-spacing:.6px;margin-top:3px}}
.card{{background:#fff;border:1px solid var(--line);border-radius:16px;padding:22px 24px;margin-bottom:16px;
  box-shadow:0 1px 2px rgba(16,24,40,.04)}}
.sechead{{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:4px}}
h2{{font-size:16px;font-weight:800;letter-spacing:-.2px;margin:0 0 12px}}
.sechead h2{{margin:0}}
.note{{color:var(--muted);font-size:13px;margin:6px 0 14px}}
.sum{{margin:0;padding-left:18px}}.sum li{{margin:5px 0;color:#3F3F46}}
.badge{{display:inline-flex;align-items:center;gap:6px;font-size:11px;font-weight:700;
  padding:4px 10px;border-radius:999px;white-space:nowrap}}
.badge .dot{{width:6px;height:6px;border-radius:50%}}
.items{{display:flex;flex-direction:column;gap:2px;margin-top:12px}}
.item{{display:flex;align-items:flex-start;gap:11px;padding:10px 10px;border-radius:10px}}
.item:hover{{background:#FAFAFC}}
.idot{{width:8px;height:8px;border-radius:50%;margin-top:6px;flex:0 0 auto}}
.itxt{{flex:1;min-width:0}}
.ilabel{{font-weight:600;font-size:13.5px}}
.idetail{{color:var(--muted);font-size:12.5px;margin-top:2px}}
.tablewrap{{overflow-x:auto;margin-top:12px;border:1px solid var(--line);border-radius:12px}}
table{{border-collapse:collapse;width:100%;font-size:12.5px}}
th{{background:#F7F7FB;text-align:left;padding:9px 12px;font-weight:700;color:#3F3F46;
  border-bottom:1px solid var(--line);white-space:nowrap}}
td{{padding:9px 12px;border-bottom:1px solid #F2F2F6;vertical-align:top}}
tr:last-child td{{border-bottom:none}}
.plan{{display:flex;flex-direction:column;gap:8px;margin-top:12px}}
.action{{display:flex;align-items:flex-start;gap:12px;padding:12px 14px;border:1px solid var(--line);
  border-radius:12px;background:#FCFCFE}}
.anum{{width:22px;height:22px;border-radius:50%;background:var(--accent);color:#fff;font-size:11px;
  font-weight:800;display:flex;align-items:center;justify-content:center;flex:0 0 auto;margin-top:1px}}
.abody{{flex:1;min-width:0}}.atext{{font-weight:600;font-size:13.5px}}
.ameta{{color:var(--muted);font-size:12px;margin-top:3px}}
.pri{{font-size:11px;font-weight:700;padding:3px 9px;border-radius:999px;white-space:nowrap}}
.foot{{text-align:center;color:#9AA0B3;font-size:12px;margin-top:26px}}
@media(max-width:560px){{.headrow{{flex-direction:column;align-items:flex-start}}h1{{font-size:22px}}}}
</style></head>
<body><div class="wrap">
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
  {summary_html}
  {''.join(sec_html)}
  {plan_html}
  <div class="foot">{footer} · {ts}</div>
</div></body></html>
"""
