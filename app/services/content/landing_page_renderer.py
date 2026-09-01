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
  "headline": str, "subheadline": str, "secondary_cta": str,
  "primary_cta": str,                            # button label, e.g. "Get Started"
  "sections": [{"kind","eyebrow","heading","body","bullets"}],
  "trust_elements": [str],                       # short proof lines, shown as a badge row
  "objections": [{"objection": str, "answer": str}],  # rendered as FAQ
  "form": {                                      # omit to render no form
     "company_id": str,                          # required if form is present - the real lead-capture endpoint
     "submit_label": str,
     "fields": [{"name","label","type","required"}],  # defaults to name/email/message if omitted
  },
  "footer_note": str,
  # Visual identity - pulled from the company's OWN live site (see brand_visuals.py),
  # never a fixed house style. Any of these missing falls back to a neutral default,
  # not an invented brand.
  "accent": str,        # hex, e.g. "#2563EB" - defaults to a neutral violet when absent
  "font_family": str,   # e.g. "Inter" - defaults to a system-safe stack when absent
  "dark": bool,         # hero theme - defaults to LIGHT when undetermined (not assumed dark)
}
"""

from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any

_DEFAULT_ACCENT = "#5B5BD6"
_DEFAULT_FONT = "Plus Jakarta Sans"
_FALLBACK_STACK = '-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif'


def _e(v: Any) -> str:
    return html.escape("" if v is None else str(v))


def _hex_rgb(h: str) -> tuple[int, int, int]:
    h = (h or "").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except (ValueError, IndexError):
        return 91, 91, 214  # _DEFAULT_ACCENT


def _mix(hexcolor: str, with_rgb: tuple[int, int, int], amount: float) -> str:
    """Blend `hexcolor` toward `with_rgb` by `amount` (0-1). Used to derive a lighter
    tint/darker shade of the ONE real accent colour, instead of inventing a second one."""
    r, g, b = _hex_rgb(hexcolor)
    wr, wg, wb = with_rgb
    r = round(r + (wr - r) * amount)
    g = round(g + (wg - g) * amount)
    b = round(b + (wb - b) * amount)
    return f"#{r:02x}{g:02x}{b:02x}"


def _luminance(hexcolor: str) -> float:
    r, g, b = _hex_rgb(hexcolor)
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255


def _slug(v: Any) -> str:
    clean = "".join(c.lower() if c.isalnum() else "-" for c in str(v or ""))
    return "-".join(p for p in clean.split("-") if p)[:48] or "section"


def _sections_html(sections: list[dict]) -> str:
    items = [s for s in (sections or []) if isinstance(s, dict) and (s.get("heading") or s.get("body"))]
    if not items:
        return ""
    rows = []
    for i, section in enumerate(items):
        bullets = [b for b in (section.get("bullets") or []) if b]
        bullet_html = ""
        if bullets:
            bullet_html = '<ul class="section-list">' + "".join(
                f'<li><span class="check">✓</span><span>{_e(b)}</span></li>' for b in bullets
            ) + "</ul>"
        eyebrow = (
            f'<div class="section-kicker">{_e(section.get("eyebrow"))}</div>'
            if section.get("eyebrow") else ""
        )
        kind = _slug(section.get("kind") or "value")
        number = f"{i + 1:02d}"
        # Side panel must carry real meaning from the section — empty decorative lines
        # look broken. Prefer explicit panel points, then bullets, then a body excerpt.
        panel_title = (
            section.get("panel_title")
            or section.get("eyebrow")
            or section.get("kind")
            or "Key points"
        )
        panel_points = [p for p in (section.get("panel_points") or []) if p]
        if not panel_points:
            panel_points = bullets[:4]
        if not panel_points and section.get("body"):
            panel_points = [str(section.get("body")).strip()[:140]]
        panel_items = "".join(
            f'<li><span class="panel-dot"></span><span>{_e(p)}</span></li>'
            for p in panel_points
        ) or f'<li><span class="panel-dot"></span><span>{_e(section.get("heading"))}</span></li>'
        rows.append(
            f'<section class="content-section {"reverse" if i % 2 else ""}" '
            f'id="{_slug(section.get("heading"))}">'
            '<div class="section-copy">'
            f'{eyebrow}<h2>{_e(section.get("heading"))}</h2>'
            f'<p>{_e(section.get("body"))}</p>{bullet_html}</div>'
            f'<div class="section-visual kind-{kind}">'
            f'<span class="visual-number">{number}</span>'
            f'<span class="visual-label">{_e(panel_title)}</span>'
            f'<ul class="panel-list">{panel_items}</ul>'
            '</div></section>'
        )
    return '<main class="content-wrap">' + "".join(rows) + "</main>"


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


def _form_html(form: dict | None, heading: str = "", subhead: str = "") -> str:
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
    <h2 class="block-h">{_e(heading or "Ready when you are")}</h2>
    <p class="form-sub">{_e(subhead or "Tell us where to reach you and we’ll take it from here.")}</p>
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
    var query = new URLSearchParams(window.location.search);
    var utm = {{}};
    ['source','medium','campaign','term','content'].forEach(function(key){{
      var value = query.get('utm_' + key);
      if (value) utm[key] = value;
    }});
    // Phase 2: Google click ids. Persist first-touch in sessionStorage so a
    // multi-page path still attributes after Google strips ?gclid= from the URL.
    ['gclid','gbraid','wbraid'].forEach(function(key){{
      var fromUrl = query.get(key);
      if (fromUrl) {{
        try {{ sessionStorage.setItem('orgos_' + key, fromUrl); }} catch (e) {{}}
        utm[key] = fromUrl;
      }} else {{
        try {{
          var stored = sessionStorage.getItem('orgos_' + key);
          if (stored) utm[key] = stored;
        }} catch (e) {{}}
      }}
    }});
    data.utm = utm;
    if (utm.gclid) data.gclid = utm.gclid;
    if (utm.gbraid) data.gbraid = utm.gbraid;
    if (utm.wbraid) data.wbraid = utm.wbraid;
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


def _final_cta_html(final_cta: dict, fallback_cta: str, has_form: bool) -> str:
    if not final_cta:
        return ""
    heading = _e(final_cta.get("heading") or "")
    body = _e(final_cta.get("body") or "")
    label = _e(final_cta.get("cta") or fallback_cta)
    if not heading:
        return ""
    href = "#get-started" if has_form else "#"
    return (
        '<section class="closing"><div class="closing-inner">'
        f'<h2>{heading}</h2><p>{body}</p>'
        f'<a href="{href}" class="hero-cta">{label}</a>'
        '</div></section>'
    )


def render_landing_page_html(spec: dict) -> str:
    company = _e(spec.get("company_name") or "")
    eyebrow = _e(spec.get("eyebrow") or "")
    headline = _e(spec.get("headline") or "")
    subheadline = _e(spec.get("subheadline") or "")
    cta = _e(spec.get("primary_cta") or "Get Started")
    secondary_cta = _e(spec.get("secondary_cta") or "")
    meta_description = _e(spec.get("meta_description") or spec.get("subheadline") or "")
    logo_url = _e(spec.get("logo_url") or "")
    footer_note = _e(spec.get("footer_note") or f"{company} · All rights reserved" if company else "")
    year = datetime.now(timezone.utc).year

    # Visual identity comes from the site itself (brand_visuals.py) - these are only the
    # fallback for whatever it couldn't determine, never a house style imposed on top.
    accent = spec.get("accent") or _DEFAULT_ACCENT
    if not (isinstance(accent, str) and accent.startswith("#") and len(accent) in (4, 7)):
        accent = _DEFAULT_ACCENT
    accent_dark = _mix(accent, (0, 0, 0), 0.55)          # for the dark-hero gradient
    accent_soft = _mix(accent, (255, 255, 255), 0.86)    # eyebrow badge bg (light theme)
    # Pale brand colours work as surfaces but fail contrast as buttons. Preserve the
    # actual colour in backgrounds and derive a related dark action colour for controls.
    action = accent_dark if _luminance(accent) > 0.72 else accent
    action_hover = _mix(action, (0, 0, 0), 0.15)
    font_family = spec.get("font_family") or _DEFAULT_FONT
    font_stack = f'"{_e(font_family)}",{_FALLBACK_STACK}'
    gfont_href = (
        f"https://fonts.googleapis.com/css2?family={_e(font_family).replace(' ', '+')}"
        ":wght@400;500;600;700;800;900&display=swap"
    )
    dark = bool(spec.get("dark"))  # undetermined (None/absent) -> light, never assumed dark

    eyebrow_html = f'<div class="eyebrow"><span class="dot"></span>{eyebrow}</div>' if eyebrow else ""
    sections_html = _sections_html(spec.get("sections") or [])
    trust_html = _trust_html(spec.get("trust_elements") or [])
    faq_html = _faq_html(spec.get("objections") or [])
    form_html = _form_html(
        spec.get("form"),
        spec.get("form_heading") or "",
        spec.get("form_subhead") or "",
    )
    final_cta_html = _final_cta_html(spec.get("final_cta") or {}, cta, bool(form_html))
    nav_items = [
        f'<a href="#{_slug(s.get("heading"))}">{_e(s.get("eyebrow") or s.get("kind") or s.get("heading"))}</a>'
        for s in (spec.get("sections") or [])[:3]
        if isinstance(s, dict) and s.get("heading")
    ]
    nav_links = "".join(nav_items)
    secondary_html = (
        f'<a class="secondary-cta" href="#{_slug((spec.get("sections") or [{}])[0].get("heading"))}">'
        f'{secondary_cta}</a>'
        if secondary_cta and spec.get("sections") else ""
    )
    brand_html = (
        f'<span class="brand"><img src="{logo_url}" alt="" loading="eager"/><b>{company}</b></span>'
        if logo_url else f'<span class="brand"><b>{company}</b></span>'
    )

    if dark:
        hero_css = f"""
.hero{{background:radial-gradient(120% 100% at 15% 0%,{accent_dark} 0%,#171320 55%,#0b0812 100%);
  color:#fff;padding:64px 24px 84px;text-align:center;position:relative;overflow:hidden}}
.hero:after{{content:"";position:absolute;inset:auto 0 0 0;height:1px;
  background:linear-gradient(90deg,transparent,{accent}80,transparent)}}
.eyebrow{{background:{accent}29;border:1px solid {accent}66;color:#fff}}
.hero .sub{{color:rgba(255,255,255,.68)}}"""
    else:
        hero_css = f"""
.hero{{background:linear-gradient(180deg,{accent_soft} 0%,var(--bg) 100%);
  color:var(--ink);padding:64px 24px 76px;text-align:center;position:relative;overflow:hidden}}
.eyebrow{{background:#fff;border:1px solid var(--line);color:{accent_dark}}}
.hero .sub{{color:var(--muted)}}"""

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<meta name="robots" content="noindex"/>
<meta name="description" content="{meta_description}"/>
<title>{headline or company or 'Landing page'}</title>
<link rel="preconnect" href="https://fonts.googleapis.com"/>
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin/>
<link href="{gfont_href}" rel="stylesheet"/>
<style>
:root{{--accent:{accent};--action:{action};--ink:#111318;--muted:#676879;--line:#ECECF0;--bg:#FAFAFC}}
*{{box-sizing:border-box}}
html{{scroll-behavior:smooth}}
body{{margin:0;background:var(--bg);color:var(--ink);font-size:15px;line-height:1.6;
  font-family:{font_stack};-webkit-font-smoothing:antialiased}}
a{{color:inherit}}
.nav{{max-width:1180px;margin:0 auto;display:flex;align-items:center;justify-content:space-between;
  gap:28px;padding:20px 24px}}
.brand{{display:flex;align-items:center;gap:10px;white-space:nowrap}}
.brand img{{width:28px;height:28px;border-radius:7px;object-fit:contain}}
.nav b{{font-size:17px;font-weight:800;letter-spacing:-.3px}}
.nav-links{{display:flex;align-items:center;gap:24px;margin-left:auto}}
.nav-links a{{font-size:13px;color:var(--muted);text-decoration:none;text-transform:capitalize}}
.nav-links a:hover{{color:var(--ink)}}
.nav a.cta{{background:var(--action);color:#fff;border-radius:10px;padding:9px 18px;font-size:13.5px;
  font-weight:700;text-decoration:none;white-space:nowrap}}
{hero_css}
.hero-inner{{max-width:880px;margin:0 auto;position:relative}}
.eyebrow{{display:inline-flex;align-items:center;gap:8px;border-radius:999px;padding:6px 16px;
  font-size:12.5px;font-weight:700;margin-bottom:22px}}
.eyebrow .dot{{width:6px;height:6px;border-radius:50%;background:var(--accent)}}
h1{{font-size:44px;line-height:1.12;font-weight:800;letter-spacing:-1.3px;margin:0 0 18px}}
.hero .sub{{font-size:18px;max-width:680px;margin:0 auto 32px}}
.hero-actions{{display:flex;align-items:center;justify-content:center;gap:14px;flex-wrap:wrap}}
.hero-cta{{display:inline-flex;align-items:center;gap:10px;background:var(--action);color:#fff;
  border:none;border-radius:12px;padding:15px 30px;font-size:15px;font-weight:700;cursor:pointer;
  text-decoration:none;box-shadow:0 10px 30px {accent}55}}
.hero-cta:hover{{background:{action_hover}}}
.secondary-cta{{display:inline-flex;padding:14px 22px;border:1px solid var(--line);border-radius:12px;
  font-size:14px;font-weight:700;text-decoration:none;background:rgba(255,255,255,.72)}}
.block{{max-width:1080px;margin:0 auto;padding:56px 24px}}
.block-h{{font-size:26px;font-weight:800;letter-spacing:-.6px;text-align:center;margin:0 0 34px}}
.content-wrap{{max-width:1180px;margin:0 auto;padding:44px 24px}}
.content-section{{display:grid;grid-template-columns:1.05fr .95fr;align-items:center;gap:72px;
  padding:76px 0;border-bottom:1px solid var(--line)}}
.content-section.reverse .section-copy{{order:2}}
.content-section.reverse .section-visual{{order:1}}
.section-kicker{{color:var(--action);font-size:12px;font-weight:800;letter-spacing:.1em;
  text-transform:uppercase;margin-bottom:14px}}
.section-copy h2{{font-size:36px;line-height:1.16;letter-spacing:-1px;margin:0 0 18px}}
.section-copy>p{{font-size:16px;color:var(--muted);margin:0;white-space:pre-line}}
.section-list{{list-style:none;padding:0;margin:25px 0 0;display:grid;gap:13px}}
.section-list li{{display:flex;gap:11px;align-items:flex-start;font-size:14px;color:#3f4250}}
.check{{display:grid;place-items:center;flex:0 0 22px;height:22px;background:{accent_soft};
  color:var(--action);border-radius:50%;font-size:11px;font-weight:900}}
.section-visual{{min-height:310px;padding:34px;border:1px solid var(--line);border-radius:28px;
  background:linear-gradient(145deg,#fff,{accent_soft});box-shadow:0 28px 70px rgba(25,25,40,.08);
  display:flex;flex-direction:column;justify-content:flex-end;position:relative;overflow:hidden}}
.section-visual:before{{content:"";position:absolute;width:210px;height:210px;border-radius:50%;
  background:var(--accent);opacity:.12;right:-45px;top:-55px}}
.visual-number{{position:absolute;top:26px;left:30px;color:var(--action);font-size:54px;
  line-height:1;font-weight:900;letter-spacing:-4px;opacity:.28}}
.visual-label{{font-size:13px;font-weight:800;text-transform:capitalize;margin-bottom:18px}}
.panel-list{{list-style:none;padding:0;margin:0;display:grid;gap:12px;position:relative;z-index:1}}
.panel-list li{{display:flex;gap:10px;align-items:flex-start;font-size:13.5px;line-height:1.45;
  color:#3f4250;background:rgba(255,255,255,.78);border:1px solid var(--line);border-radius:12px;
  padding:10px 12px}}
.panel-dot{{flex:0 0 8px;height:8px;margin-top:5px;border-radius:50%;background:var(--action)}}
.trust{{padding-top:8px;padding-bottom:8px}}
.trust-row{{display:flex;flex-wrap:wrap;justify-content:center;gap:12px}}
.trust-chip{{font-size:12.5px;font-weight:700;color:#3F3F46;background:{accent_soft};border-radius:999px;
  padding:8px 16px}}
.faq{{max-width:720px;margin:0 auto;display:flex;flex-direction:column;gap:10px}}
.faq-item{{border:1px solid var(--line);border-radius:12px;padding:16px 20px;background:#fff}}
.faq-item summary{{cursor:pointer;font-weight:700;font-size:14.5px;list-style:none;
  display:flex;justify-content:space-between;align-items:center;gap:12px}}
.faq-item summary::-webkit-details-marker{{display:none}}
.faq-plus{{color:var(--action);font-size:18px;font-weight:800;transition:transform .15s}}
.faq-item[open] .faq-plus{{transform:rotate(45deg)}}
.faq-a{{color:var(--muted);font-size:13.8px;margin-top:12px}}
.closing{{max-width:1180px;margin:34px auto 64px;padding:0 24px}}
.closing-inner{{border-radius:28px;padding:70px 32px;text-align:center;color:#fff;
  background:linear-gradient(135deg,{accent_dark},var(--action));box-shadow:0 24px 70px {accent}30}}
.closing h2{{font-size:38px;line-height:1.15;letter-spacing:-1px;margin:0 auto 14px;max-width:720px}}
.closing p{{max-width:600px;margin:0 auto 28px;color:rgba(255,255,255,.78)}}
.closing .hero-cta{{background:#fff;color:{accent_dark};box-shadow:none}}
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
.submit-btn{{width:100%;background:var(--action);color:#fff;border:none;border-radius:10px;
  padding:14px;font-size:14.5px;font-weight:700;cursor:pointer;margin-top:4px}}
.submit-btn:hover{{background:{action_hover}}}
.form-msg{{text-align:center;font-size:12.5px;margin-top:12px;min-height:16px}}
.form-msg.ok{{color:#15803D;font-weight:700}}
.form-msg.err{{color:#B91C1C;font-weight:700}}
.foot{{max-width:1080px;margin:0 auto;padding:30px 24px 40px;text-align:center;color:#9AA0B3;font-size:12px}}
@media(max-width:760px){{.nav-links{{display:none}}h1{{font-size:34px}}.hero{{padding:48px 20px 64px}}
  .content-section{{grid-template-columns:1fr;gap:28px;padding:50px 0}}.content-section.reverse .section-copy,
  .content-section.reverse .section-visual{{order:initial}}.section-copy h2{{font-size:29px}}
  .section-visual{{min-height:230px}}.form-card{{padding:28px 22px}}.closing h2{{font-size:30px}}}}
</style></head>
<body>
<div class="nav">{brand_html}<div class="nav-links">{nav_links}</div>{f'<a class="cta" href="#get-started">{cta}</a>' if form_html else ""}</div>
<section class="hero"><div class="hero-inner">
  {eyebrow_html}
  <h1>{headline}</h1>
  <div class="sub">{subheadline}</div>
  <div class="hero-actions"><a class="hero-cta" href="{'#get-started' if form_html else '#'}">{cta}</a>{secondary_html}</div>
</div></section>
{trust_html}
{sections_html}
{faq_html}
{final_cta_html}
{form_html}
<div class="foot">{footer_note} · {year}</div>
</body></html>
"""
