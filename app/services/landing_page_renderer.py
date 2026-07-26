"""
Renders a structured landing-page spec into a real, self-contained marketing page -
a preview the founder can open and judge before anything goes live (LandingPageRepository
+ approval handle the "make it public" step separately). One renderer, one visual product,
the same way report_renderer gives every audit/report a consistent look.

All agent-provided text is HTML-escaped at render time - this is a file a human (and, once
published, a stranger) opens in a browser, so untrusted model output must never become
live markup.

Spec (all optional except company_name + headline):
{
  "company_name": str, "eyebrow": str,           # small pill above the headline, e.g. "Now in Public Beta"
  "headline": str, "subheadline": str,
  "primary_cta": str,                            # button label, e.g. "Get Started"
  "sections": [{"heading": str, "body": str}],   # narrative/benefit blocks -> 3-up cards when there are 2-4 short ones
  "trust_elements": [str],                       # short proof lines, shown as a badge row
  "objections": [{"objection": str, "answer": str}],  # rendered as FAQ
  "form": {                                      # omit to render no form
     "company_id": str,                          # required if form is present - the real lead-capture endpoint
     "submit_label": str,
     "fields": [{"name","label","type","required"}],  # defaults to name/email/message if omitted
  },
  "footer_note": str,
}
"""

from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any

_ACCENT = "#7C3AED"
_ACCENT_2 = "#22D3EE"


def _e(v: Any) -> str:
    return html.escape("" if v is None else str(v))


def _sections_html(sections: list[dict]) -> str:
    items = [s for s in (sections or []) if isinstance(s, dict) and (s.get("heading") or s.get("body"))]
    if not items:
        return ""
    if len(items) <= 4:
        cards = "".join(
            f'<div class="feat"><h3>{_e(s.get("heading"))}</h3><p>{_e(s.get("body"))}</p></div>'
            for s in items
        )
        return f'<section class="block"><div class="feats">{cards}</div></section>'
    # More than a tidy grid can hold - alternate full-width narrative blocks instead.
    rows = "".join(
        f'<div class="story"><h2>{_e(s.get("heading"))}</h2><p>{_e(s.get("body"))}</p></div>'
        for s in items
    )
    return f'<section class="block">{rows}</section>'


def _trust_html(elements: list[str]) -> str:
    items = [t for t in (elements or []) if t]
    if not items:
        return ""
    chips = "".join(f'<span class="trust-chip">{_e(t)}</span>' for t in items)
    return f'<section class="block trust"><div class="trust-row">{chips}</div></section>'


def _faq_html(objections: list[dict]) -> str:
    items = [o for o in (objections or []) if isinstance(o, dict) and o.get("objection")]
    if not items:
        return ""
    rows = "".join(
        f'<details class="faq-item"><summary>{_e(o.get("objection"))}'
        f'<span class="faq-plus">+</span></summary><div class="faq-a">{_e(o.get("answer"))}</div></details>'
        for o in items
    )
    return f'<section class="block"><h2 class="block-h">Questions worth answering up front</h2><div class="faq">{rows}</div></section>'


def _form_html(form: dict | None) -> str:
    if not form or not form.get("company_id"):
        return ""
    company_id = _e(form["company_id"])
    submit_label = _e(form.get("submit_label") or "Get Started")
    fields = form.get("fields") or [
        {"name": "name", "label": "Name", "type": "text", "required": True},
        {"name": "email", "label": "Work email", "type": "email", "required": True},
        {"name": "message", "label": "What are you hoping to solve?", "type": "textarea", "required": False},
    ]
    field_html = ""
    for f in fields:
        name = _e(f.get("name") or "field")
        label = _e(f.get("label") or name.title())
        ftype = (f.get("type") or "text").lower()
        required = "required" if f.get("required") else ""
        req_mark = " *" if f.get("required") else ""
        if ftype == "textarea":
            field_html += (
                f'<label class="field">{label}{req_mark}'
                f'<textarea name="{name}" rows="3" {required}></textarea></label>'
            )
        else:
            itype = ftype if ftype in ("email", "tel", "text") else "text"
            field_html += (
                f'<label class="field">{label}{req_mark}'
                f'<input name="{name}" type="{itype}" {required}/></label>'
            )
    return f"""
<section class="block form-block" id="get-started">
  <div class="form-card">
    <h2 class="block-h">Ready when you are</h2>
    <p class="form-sub">Takes about ten seconds.</p>
    <form id="lp-form" novalidate>
      <input type="text" name="website" class="hp" tabindex="-1" autocomplete="off"/>
      {field_html}
      <button type="submit" class="submit-btn">{submit_label}</button>
      <div class="form-msg" id="lp-msg" role="status"></div>
    </form>
  </div>
</section>
<script>
(function(){{
  var f = document.getElementById('lp-form');
  var msg = document.getElementById('lp-msg');
  f.addEventListener('submit', function(ev){{
    ev.preventDefault();
    var data = {{}};
    new FormData(f).forEach(function(v,k){{ data[k]=v; }});
    data.source = 'landing_page';
    data.page = window.location.pathname;
    msg.textContent = 'Sending...';
    msg.className = 'form-msg';
    fetch('/api/v1/leads/public/{company_id}', {{
      method: 'POST',
      headers: {{'Content-Type':'application/json'}},
      body: JSON.stringify(data)
    }}).then(function(r){{ return r.json().then(function(j){{ return {{ok:r.ok, j:j}}; }}); }})
      .then(function(res){{
        if (res.ok) {{
          f.reset();
          f.querySelectorAll('input,textarea,button').forEach(function(el){{ el.disabled = true; }});
          msg.textContent = "Thanks - we'll be in touch shortly.";
          msg.className = 'form-msg ok';
        }} else {{
          msg.textContent = (res.j && res.j.error && res.j.error.message) || 'Something went wrong - try again.';
          msg.className = 'form-msg err';
        }}
      }}).catch(function(){{
        msg.textContent = 'Could not reach the server - try again in a moment.';
        msg.className = 'form-msg err';
      }});
  }});
}})();
</script>"""


def render_landing_page_html(spec: dict) -> str:
    company = _e(spec.get("company_name") or "")
    eyebrow = _e(spec.get("eyebrow") or "")
    headline = _e(spec.get("headline") or "")
    subheadline = _e(spec.get("subheadline") or "")
    cta = _e(spec.get("primary_cta") or "Get Started")
    footer_note = _e(spec.get("footer_note") or f"{company} · All rights reserved" if company else "")
    year = datetime.now(timezone.utc).year

    eyebrow_html = f'<div class="eyebrow"><span class="dot"></span>{eyebrow}</div>' if eyebrow else ""
    sections_html = _sections_html(spec.get("sections") or [])
    trust_html = _trust_html(spec.get("trust_elements") or [])
    faq_html = _faq_html(spec.get("objections") or [])
    form_html = _form_html(spec.get("form"))

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<meta name="robots" content="noindex"/>
<title>{headline or company or 'Landing page'}</title>
<link rel="preconnect" href="https://fonts.googleapis.com"/>
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin/>
<link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800;900&display=swap" rel="stylesheet"/>
<style>
:root{{--accent:{_ACCENT};--accent2:{_ACCENT_2};--ink:#111318;--muted:#676879;--line:#ECECF0;--bg:#FAFAFC}}
*{{box-sizing:border-box}}
html{{scroll-behavior:smooth}}
body{{margin:0;background:var(--bg);color:var(--ink);font-size:15px;line-height:1.6;
  font-family:"Plus Jakarta Sans",-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
  -webkit-font-smoothing:antialiased}}
a{{color:inherit}}
.nav{{max-width:1080px;margin:0 auto;display:flex;align-items:center;justify-content:space-between;
  padding:22px 24px}}
.nav b{{font-size:17px;font-weight:800;letter-spacing:-.3px}}
.nav a.cta{{background:var(--accent);color:#fff;border-radius:10px;padding:9px 18px;font-size:13.5px;
  font-weight:700;text-decoration:none;white-space:nowrap}}
.hero{{background:radial-gradient(120% 100% at 15% 0%,#241c3d 0%,#150f27 55%,#0b0812 100%);
  color:#fff;padding:64px 24px 84px;text-align:center;position:relative;overflow:hidden}}
.hero:after{{content:"";position:absolute;inset:auto 0 0 0;height:1px;
  background:linear-gradient(90deg,transparent,rgba(124,58,237,.5),transparent)}}
.hero-inner{{max-width:760px;margin:0 auto;position:relative}}
.eyebrow{{display:inline-flex;align-items:center;gap:8px;background:rgba(124,58,237,.16);
  border:1px solid rgba(124,58,237,.4);color:#C9B8FF;border-radius:999px;padding:6px 16px;
  font-size:12.5px;font-weight:700;margin-bottom:22px}}
.eyebrow .dot{{width:6px;height:6px;border-radius:50%;background:var(--accent2)}}
h1{{font-size:44px;line-height:1.12;font-weight:800;letter-spacing:-1.3px;margin:0 0 18px}}
.hero .sub{{font-size:17px;color:rgba(255,255,255,.68);max-width:560px;margin:0 auto 32px}}
.hero-cta{{display:inline-flex;align-items:center;gap:10px;background:var(--accent);color:#fff;
  border:none;border-radius:12px;padding:15px 30px;font-size:15px;font-weight:700;cursor:pointer;
  text-decoration:none;box-shadow:0 10px 30px rgba(124,58,237,.4)}}
.hero-cta:hover{{background:#6D28D9}}
.block{{max-width:1080px;margin:0 auto;padding:56px 24px}}
.block-h{{font-size:26px;font-weight:800;letter-spacing:-.6px;text-align:center;margin:0 0 34px}}
.feats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:20px}}
.feat{{background:#fff;border:1px solid var(--line);border-radius:16px;padding:26px 24px}}
.feat h3{{font-size:16.5px;font-weight:800;letter-spacing:-.2px;margin:0 0 9px}}
.feat p{{font-size:13.8px;color:var(--muted);margin:0}}
.story{{max-width:680px;margin:0 auto 40px;text-align:center}}
.story:last-child{{margin-bottom:0}}
.story h2{{font-size:22px;font-weight:800;letter-spacing:-.4px;margin:0 0 10px}}
.story p{{font-size:14.5px;color:var(--muted);margin:0}}
.trust{{padding-top:8px;padding-bottom:8px}}
.trust-row{{display:flex;flex-wrap:wrap;justify-content:center;gap:12px}}
.trust-chip{{font-size:12.5px;font-weight:700;color:#3F3F46;background:#F1EEFB;border-radius:999px;
  padding:8px 16px}}
.faq{{max-width:720px;margin:0 auto;display:flex;flex-direction:column;gap:10px}}
.faq-item{{border:1px solid var(--line);border-radius:12px;padding:16px 20px;background:#fff}}
.faq-item summary{{cursor:pointer;font-weight:700;font-size:14.5px;list-style:none;
  display:flex;justify-content:space-between;align-items:center;gap:12px}}
.faq-item summary::-webkit-details-marker{{display:none}}
.faq-plus{{color:var(--accent);font-size:18px;font-weight:800;transition:transform .15s}}
.faq-item[open] .faq-plus{{transform:rotate(45deg)}}
.faq-a{{color:var(--muted);font-size:13.8px;margin-top:12px}}
.form-block{{padding-top:8px}}
.form-card{{max-width:480px;margin:0 auto;background:#fff;border:1px solid var(--line);border-radius:20px;
  padding:38px 34px;box-shadow:0 20px 50px rgba(20,10,40,.08)}}
.form-sub{{text-align:center;color:var(--muted);font-size:13.5px;margin:-20px 0 22px}}
.field{{display:flex;flex-direction:column;gap:6px;font-size:12.5px;font-weight:700;color:#3F3F46;
  margin-bottom:14px}}
.field input,.field textarea{{font-family:inherit;font-size:14px;font-weight:400;color:var(--ink);
  border:1px solid var(--line);border-radius:10px;padding:11px 13px;resize:vertical;outline:none}}
.field input:focus,.field textarea:focus{{border-color:var(--accent)}}
.hp{{position:absolute;left:-9999px;opacity:0}}
.submit-btn{{width:100%;background:var(--accent);color:#fff;border:none;border-radius:10px;
  padding:14px;font-size:14.5px;font-weight:700;cursor:pointer;margin-top:4px}}
.submit-btn:hover{{background:#6D28D9}}
.form-msg{{text-align:center;font-size:12.5px;margin-top:12px;min-height:16px}}
.form-msg.ok{{color:#15803D;font-weight:700}}
.form-msg.err{{color:#B91C1C;font-weight:700}}
.foot{{max-width:1080px;margin:0 auto;padding:30px 24px 40px;text-align:center;color:#9AA0B3;font-size:12px}}
@media(max-width:560px){{h1{{font-size:32px}}.hero{{padding:48px 20px 64px}}.form-card{{padding:28px 22px}}}}
</style></head>
<body>
<div class="nav"><b>{company or ""}</b>{f'<a class="cta" href="#get-started">{cta}</a>' if form_html else ""}</div>
<section class="hero"><div class="hero-inner">
  {eyebrow_html}
  <h1>{headline}</h1>
  <div class="sub">{subheadline}</div>
  <a class="hero-cta" href="{'#get-started' if form_html else '#'}">{cta}</a>
</div></section>
{sections_html}
{trust_html}
{faq_html}
{form_html}
<div class="foot">{footer_note} · {year}</div>
</body></html>
"""
