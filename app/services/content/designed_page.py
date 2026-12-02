"""A post image designed from scratch each time, as a web page, by a model that thinks first.

The set card (coded_card) never misspells and never invents, but it is one layout: every
introduction came back as a headline over three tiles, and the founder's verdict was that
the picture had no life in it. The drawn canvas has life and lies - an invented app window,
a stock face, "Get 20 qualified leads this week". This sits between them: the writing model
decides what the picture should SHOW for this post (a before-and-after, a diagram of how it
works, the moment the product is used...) and builds it in HTML, CSS and SVG, looking at the
company's own site for its feel. The browser sets the words, so nothing is misspelt; every
word is checked against what the founder, the post and the site said; the frame is measured
for anything cut off or too small to read; and the same read-back QA judges the finish.

Anything that fails falls through to the set card and then the drawn canvas, so this can
only add a better picture.
"""
from __future__ import annotations

import base64
import re
import uuid
from io import BytesIO
from pathlib import Path

from app.core.logger import get_logger
from app.services.content.coded_card import (_FONT_HOSTS, _addresses, _logo_uri, _size,
                                             unsourced_on_card)

log = get_logger(__name__)

_DESIGN = """You are the senior brand designer for {company}. Design ONE {platform} image for
the post below, as a single HTML page of exactly {w}x{h} pixels. The attached image is
{company}'s own website: match its feel - type, colour, shapes, mood.

THE POST:
{content}

WHAT THE FOUNDER AND THE SITE HAVE SAID - the only facts there are:
{sources}
{apart}
THINK LIKE A DESIGNER FIRST. Decide the one idea this image SHOWS, so someone scrolling gets
the post's point in two seconds without reading the caption. When the post is about the
company itself, the image carries what the site sells AT HEART and the shape the site gives
it (how it is organised), never a bare list of tasks or deliverables - and what SETS IT APART,
when that is given above, is the thing the image makes visible. Never name, show or allude to
a competitor. Pick what fits THIS post: a
before-and-after, a small diagram of how it works, the one moment the product is used, a
line set huge, a simple flow, a comparison, a checklist - or something better. Never just a
headline over a gradient.
Vary the composition as a designer would across a feed: type alone set huge, the visual
taking most of the frame, centred, split, layered - whatever serves this idea, not one
habit. The LOOK does not vary: it is the site's own, so the image reads as coming from the
same place as the site.{recent}{site_file}

THE SITE'S OWN LOOK, read off the live page:
{look}

RULES
- At most {max_words} words on the image. Every word comes from the post or the facts above.
  No figure, name, feature, customer, quote or result that is not there. A web address only
  exactly as written there, without https:// or a path.
- If you depict the product - a message, a button, a step - it shows only what the post or
  the facts say it does. No invented features, numbers, names or people, and no stock or
  imagined photos - the only pictures are the site's own, below, when there are any.
- The logo is the file {{LOGO}}: use it only as <img src="{{LOGO}}">, never draw or trace it.
  Place it where a designer would - clearly visible, not huge.{logo_rule}
- Ground, ink and accents are the site's, above. The ground is the site's ground or a soft
  tint of it - never a dark ground on a light site, or a light one on a dark site.
- Type is the site's own families, above, loaded from Google Fonts with a <link> by exactly
  those names (for one that is not on Google Fonts, the closest that is). Nothing smaller
  than 15px. A large, confident headline.
- Everything inside the frame: no negative offsets, nothing cut at an edge; glows and
  textures as background gradients, never as elements hanging off the frame. html and body
  exactly {w}px by {h}px, overflow hidden, with an explicit background.
- Plain HTML, CSS and inline SVG only. No <script>, no external images, no request except
  Google Fonts.
{taste}
Start the document with <!-- idea: one sentence on what the image shows -->, then the HTML.
Return only the HTML document."""

_FIX = """Your {platform} image for {company} came back from review with these problems:
{problems}

Return the same design with only those fixed - same idea and layout. Every rule it was made
under still holds: words only from the post and the facts, the logo only as
<img src="{{LOGO}}">, nothing outside the {w}x{h} frame, nothing smaller than 15px, plain
HTML, CSS and SVG, and the site's own look:
{look}
Return only the HTML document, starting with the same idea comment.

THE POST:
{content}

THE DESIGN:
{html}"""

#: What a page may not contain, whoever wrote it: it is rendered on our server.
_STRIP = [
    (re.compile(r"<script\b.*?</script\s*>", re.S | re.I), ""),
    (re.compile(r"<script\b[^>]*>", re.I), ""),
    (re.compile(r"<(iframe|object|embed|frame|frameset|base|link(?![^>]*fonts\.googleapis))\b[^>]*>"
                r"(?:.*?</\1\s*>)?", re.S | re.I), ""),
    (re.compile(r"<meta\b[^>]*http-equiv[^>]*>", re.I), ""),
    (re.compile(r"\son[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I), ""),
    (re.compile(r"javascript:", re.I), ""),
]

#: Measured on the rendered page: what is cut at the edge, and what is too small to read.
_LAYOUT_JS = """() => {
  const W = innerWidth, H = innerHeight, out = [], tiny = [], faces = {};
  for (const el of document.body.querySelectorAll('*')) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || +cs.opacity === 0) continue;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const own = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (own && (r.right > W + 1 || r.bottom > H + 1 || r.left < -1 || r.top < -1))
      out.push(el.textContent.trim().slice(0, 40));
    if (own && parseFloat(cs.fontSize) < 14) tiny.push(el.textContent.trim().slice(0, 40));
    if (own) {
      const fam = cs.fontFamily.split(',')[0].replace(/["']/g, '').trim();
      const n = el.textContent.trim().length;
      faces[fam] = (faces[fam] || 0) + n;
    }
  }
  return {out: out.slice(0, 6), tiny: tiny.slice(0, 6), faces};
}"""


def clean_html(raw: str) -> tuple[str, str]:
    """The model's page with nothing in it that runs, and the idea it named."""
    html = (raw or "").strip()
    fenced = re.search(r"```(?:html)?\s*(.*?)```", html, re.S | re.I)
    if fenced:
        html = fenced.group(1).strip()
    idea_m = re.search(r"<!--\s*idea:\s*(.*?)-->", html, re.S | re.I)
    idea = " ".join(idea_m.group(1).split())[:240] if idea_m else ""
    start = re.search(r"<!doctype html|<html", html, re.I)
    if start:
        html = html[start.start():]
    for rx, sub in _STRIP:
        html = rx.sub(sub, html)
    return html, idea


def _site_jpeg(png: bytes) -> str:
    """The site screenshot, small enough to send: 1024 wide, JPEG."""
    try:
        from PIL import Image
        im = Image.open(BytesIO(png)).convert("RGB")
        im.thumbnail((1024, 1024))
        buf = BytesIO()
        im.save(buf, format="JPEG", quality=82)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return ""


def _render(html: str, out: Path, w: int, h: int) -> dict:
    """Photograph the page as designed - no type-fit: the designer's sizes are the design."""
    from app.core.page_render import browser

    def gate(route):
        url = route.request.url
        if url.startswith("data:") or any(f"//{host}/" in url for host in _FONT_HOSTS):
            return route.continue_()
        return route.abort()

    try:
        with browser(extra_args=("--font-render-hinting=none",)) as b:
            page = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=2)
            page.route("**/*", gate)
            page.set_content(html, wait_until="networkidle", timeout=30000)
            try:
                page.evaluate("document.fonts.ready")
            except Exception:
                pass
            page.wait_for_timeout(200)
            lines = page.evaluate(
                "() => document.body.innerText.split('\\n').map(s => s.trim()).filter(Boolean)")
            layout = page.evaluate(_LAYOUT_JS)
            head = page.evaluate(
                "() => { const h = document.querySelector('h1'); return h ? h.innerText.trim() : '' }")
            page.screenshot(path=str(out), type="png")
    except Exception as e:
        return {"error": f"render failed: {e}"}
    if not out.exists() or out.stat().st_size < 1000:
        return {"error": "the renderer produced no image"}
    return {"lines": [str(x) for x in (lines or [])][:40], "layout": layout or {},
            "headline": " ".join(str(head or "").split())}


def _labelled(claim: str, labels: list[str]) -> bool:
    """Whether a flagged name is one the site gives a picture of its own."""
    quote = claim.split('" - ')[0].strip('"').lower()
    words = set(re.findall(r"[a-z0-9]+", quote))
    return bool(words) and any(words <= set(re.findall(r"[a-z0-9]+", lab.lower())) for lab in labels)


def _is_mark(path: str) -> bool:
    """Whether the logo is a symbol without a name: about as tall as it is wide once its
    empty margins are trimmed. A wordmark is wide; a lockup with the name is wide too."""
    try:
        from PIL import Image, ImageChops
        im = Image.open(path).convert("RGBA")
        box = im.getchannel("A").getbbox()
        if box is None or box == (0, 0, im.width, im.height):
            # No transparency to trim by: trim the white around it instead.
            rgb = im.convert("RGB")
            box = ImageChops.difference(rgb, Image.new("RGB", rgb.size, (255, 255, 255))).getbbox()
        if not box:
            return False
        w, h = box[2] - box[0], box[3] - box[1]
        return h > 0 and w / h < 1.8
    except Exception:
        return False


def _pics_block(pics: list[dict]) -> str:
    if not pics:
        return ""
    listing = "\n".join(f'- {{PIC:{p["id"]}}} "{p["name"]}" ({p["w"]}x{p["h"]})' for p in pics)
    return ("\n\nPICTURES FROM THE COMPANY'S OWN SITE - real, published by them. The second "
            "attached image shows each one under its id:\n" + listing + "\n"
            'Place one only as <img src="{PIC:p3}"> with its own id - crop it, round it, frame '
            "it; never redraw, recolour or relabel it. A person in them is named only as the "
            "facts above name them. Use them where they make the idea stronger - the team, the "
            "person who does the work, the product - not as decoration.")


def _look(agent, site_look) -> dict:
    """The site's look from the live page, else what the brand kit recorded."""
    try:
        look = dict(site_look(agent) or {})
    except Exception as e:
        log.debug(f"site look unreadable: {e}")
        look = {}
    if not look.get("ground") or not look.get("fonts"):
        try:
            kit = agent._brand_surface() if hasattr(agent, "_brand_surface") else {}
        except Exception:
            kit = {}
        look.setdefault("ground", kit.get("ground") or "")
        look.setdefault("ink", kit.get("ink") or "")
        if not look.get("fonts") and kit.get("font"):
            look["fonts"] = [kit["font"]]
    return look


def _describe(look: dict, palette: list[str]) -> str:
    lines = []
    if look.get("ground"):
        lines.append(f"- Ground: {look['ground']}")
    if look.get("ink"):
        lines.append(f"- Text: {look['ink']}" + (f", secondary text {look['muted']}"
                                                  if look.get("muted") else ""))
    accents = look.get("accents") or [c for c in palette if c not in (look.get("ground"),
                                                                       look.get("ink"))][:3]
    if accents:
        lines.append(f"- Accents: {', '.join(accents)}")
    if look.get("fonts"):
        lines.append(f"- Typefaces, most used first: {', '.join(look['fonts'])}")
    if palette:
        lines.append(f"- Also measured off the site and logo: {', '.join(palette)}")
    return "\n".join(lines) or "- Not readable: take the look from the attached site image."


def _lum(hex_: str) -> float:
    h = (hex_ or "").lstrip("#")
    if len(h) != 6:
        return -1.0
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _off_look(look: dict, faces: dict, image: Path) -> list[str]:
    """Where the rendered image left the site's look: its typeface, or a ground the wrong way.

    Checked in code because the first designs, told only "the site's feel", came back on a
    dark ground in a face the site never uses, beside a cream site set in DM Sans.
    """
    bad: list[str] = []
    fonts = [f.lower() for f in look.get("fonts") or []]
    if fonts and faces:
        total = sum(faces.values()) or 1
        ours = sum(n for f, n in faces.items() if f.lower() in fonts)
        if ours / total < 0.6:
            used = max(faces, key=faces.get)
            bad.append(f"the type is set in {used}, not the site's own "
                       f"{' / '.join(look['fonts'][:2])}")
    ground = _lum(look.get("ground") or "")
    if ground >= 0 and image.exists():
        try:
            from PIL import Image
            im = Image.open(image).convert("RGB")
            w, h = im.size
            pts = [(int(w * x), int(h * y)) for x in (0.03, 0.5, 0.97) for y in (0.04, 0.96)]
            seen = sum(0.2126 * r / 255 + 0.7152 * g / 255 + 0.0722 * b / 255
                       for r, g, b in (im.getpixel(p) for p in pts)) / len(pts)
            if ground > 0.6 and seen < 0.35:
                bad.append(f"the ground is dark; the site's is light ({look['ground']})")
            elif ground < 0.35 and seen > 0.65:
                bad.append(f"the ground is light; the site's is dark ({look['ground']})")
        except Exception as e:
            log.debug(f"ground check skipped: {e}")
    return bad


def _recent_ideas(company_id: str) -> list[str]:
    """What this company's last designed images showed, so the next one shows something else."""
    try:
        from app.db.client import supabase
        rows = (supabase.table("creative_assets").select("full_prompt")
                .eq("company_id", company_id).eq("style", "designed-page")
                .order("created_at", desc=True).limit(3).execute().data or [])
        return [str(r.get("full_prompt") or "").removeprefix("designed page / ").strip()
                for r in rows if r.get("full_prompt")]
    except Exception:
        return []


#: How long the site's pictures are kept before they are read again.
_PICS_TTL = 7 * 24 * 3600
_PIC_RE = re.compile(r"\{PIC:(p\d{1,2})\}")


def site_pics(agent) -> list[dict]:
    """The pictures the company publishes on its own site, saved once a week.

    The designs drew Alex as a star icon in a box while the site shows Alex - and the rest
    of the team - as portraits. What a company shows the world is what its post may show:
    these are offered to the designer by id, and placed as the files themselves.
    Share banners are left out: they carry their own words, which the post image would then
    repeat unchecked.
    """
    import json as _json
    import time as _time
    from app.services.content.asset_generation_service import _STORAGE_ROOT
    base = _STORAGE_ROOT / agent.company_id / "brand" / "site_pics"
    index = base / "index.json"
    try:
        if index.exists() and _time.time() - index.stat().st_mtime < _PICS_TTL:
            rows = _json.loads(index.read_text(encoding="utf-8"))
            return [r for r in rows if (base / r["file"]).exists()]
    except Exception:
        pass
    try:
        site = (agent._company_website() or "").strip()
    except Exception:
        site = ""
    if not site:
        return []
    try:
        from app.services.content.deck_pictures import site_pictures
        got = site_pictures(site if site.startswith("http") else "https://" + site)
    except Exception as e:
        log.info(f"site pictures unreadable: {e}")
        return []
    rows = []
    base.mkdir(parents=True, exist_ok=True)
    for pic in got.get("pictures") or []:
        if "og:image" in str(pic.source) or "banner" in str(pic.name).lower():
            continue
        try:
            im = pic.image.copy()
            im.thumbnail((720, 720))
            name = f"{pic.id}.png"
            im.save(base / name, format="PNG", optimize=True)
            rows.append({"id": pic.id, "name": str(pic.name)[:60], "file": name,
                         "w": im.width, "h": im.height})
        except Exception as e:
            log.debug(f"site picture {pic.id} not kept: {e}")
    try:
        index.write_text(_json.dumps(rows), encoding="utf-8")
    except Exception:
        pass
    return rows


def _pics_sheet(agent, pics: list[dict]) -> str:
    """One labelled contact sheet of the site's pictures, so the designer sees what each is."""
    if not pics:
        return ""
    try:
        from PIL import Image, ImageDraw
        from app.services.content.asset_generation_service import _STORAGE_ROOT
        base = _STORAGE_ROOT / agent.company_id / "brand" / "site_pics"
        cell, cols = 180, 6
        rows_n = (len(pics) + cols - 1) // cols
        sheet = Image.new("RGB", (cell * cols, (cell + 26) * rows_n), "white")
        draw = ImageDraw.Draw(sheet)
        for k, p in enumerate(pics):
            im = Image.open(base / p["file"]).convert("RGBA")
            im.thumbnail((cell - 10, cell - 10))
            x, y = (k % cols) * cell, (k // cols) * (cell + 26)
            sheet.paste(im, (x + 5, y + 5), im)
            draw.text((x + 6, y + cell - 2), f"{p['id']} {p['name'][:20]}", fill="black")
        buf = BytesIO()
        sheet.save(buf, format="JPEG", quality=80)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception as e:
        log.debug(f"picture sheet skipped: {e}")
        return ""


def _place_pics(agent, html: str, pics: list[dict]) -> tuple[str, list[str]]:
    """Put the real files where the design named them; an id it made up is a fault."""
    from app.services.content.asset_generation_service import _STORAGE_ROOT
    base = _STORAGE_ROOT / agent.company_id / "brand" / "site_pics"
    known = {p["id"]: p for p in pics}
    bad: list[str] = []
    cache: dict[str, str] = {}

    def sub(m):
        pid = m.group(1)
        if pid not in known:
            bad.append(f"{{PIC:{pid}}} is not one of the site's pictures")
            return ""
        if pid not in cache:
            cache[pid] = ("data:image/png;base64,"
                          + base64.b64encode((base / known[pid]["file"]).read_bytes()).decode())
        return cache[pid]
    return _PIC_RE.sub(sub, html), bad


def _ask(prompt: str, site_uri: str, sheet_uri: str = "") -> str:
    from app.services.content.prose_model import COPY_PROVIDERS, prose_complete
    content: list | str = prompt
    images = [u for u in (site_uri, sheet_uri) if u]
    if images:
        content = [{"type": "text", "text": prompt}] + [
            {"type": "image_url", "image_url": {"url": u}} for u in images]
    # Medium thinking: this is the one call where deciding what to show IS the work.
    return prose_complete([{"role": "user", "content": content}], temperature=0.9,
                          max_tokens=16000, providers=COPY_PROVIDERS or None,
                          reasoning_effort="medium")


def design_page(agent, *, headline: str, content: str, platform: str,
                request: str = "") -> dict:
    """Think, design, render and check one post image. {} when this path cannot run."""
    from app.core.gemini_client import gemini_is_resting
    from app.core.page_render import renderer_available
    from app.services.content.canvas_designer import (_check, _palette, _site_address,
                                                      _site_references, _taste, site_look)
    if gemini_is_resting() or not renderer_available():
        return {}
    logo = agent._brand_logo_path()
    if not logo:
        return {}
    company = ""
    try:
        company = (agent._company_name() if hasattr(agent, "_company_name") else "") or ""
    except Exception:
        pass
    company = company or "the company"
    try:
        sources = str(agent.claim_sources() or "")
    except Exception:
        sources = ""
    said = str(getattr(getattr(agent, "_job", None), "request", "") or "").strip()
    if said and said not in sources:
        sources = f"WHAT THE FOUNDER SAID IN THIS REQUEST:\n{said[:2000]}\n\n{sources}"
    website = _site_address(agent)
    facts = "\n".join(x for x in (sources, request, content, company, website) if x)
    refs, _ = _site_references(agent, "")
    palette = _palette(refs[0], Path(logo).read_bytes()) if refs else []
    site_uri = _site_jpeg(refs[0]) if refs else ""
    look = _look(agent, site_look)
    if look.get("ground"):
        # The live page's own colours lead; the screenshot's measured ones follow.
        palette = [c for c in dict.fromkeys([look["ground"], look.get("ink") or "",
                                             *look.get("accents", []), *palette]) if c]
    w, h = _size(platform)
    logo_uri = _logo_uri(str(logo))
    # A mark alone says nothing to someone who has not met the brand: the first designs
    # put the bare symbol in the corner and the company's name nowhere on the image.
    mark_only = _is_mark(str(logo))
    logo_rule = (f"\n  The logo is a symbol without the name: set \"{company}\" beside it, in the "
                 "site's type, as the brand's lockup." if mark_only else "")
    try:
        from app.services.departments.marketing_foundation import stand_apart
        apart, rivals = stand_apart(agent.company_id)
    except Exception:
        apart, rivals = "", []
    pics = site_pics(agent)
    # The site's own labels for its pictures are its words too: named off a product photo
    # (a product name read off its photo), a design was refused because only the page text was a source.
    labels = [str(p.get("name") or "") for p in pics if p.get("name")]
    facts = "\n".join([facts, *labels])
    sheet_uri = _pics_sheet(agent, pics)
    recent = _recent_ideas(agent.company_id)
    prompt = _DESIGN.format(
        company=company, platform=platform, w=w, h=h,
        content=(content or headline)[:1500], sources=sources[:6000] or "(none)",
        apart=(("WHAT SETS THE COMPANY APART - its playbook's competitor analysis, for the "
                "idea; every word on the image still comes from the facts above:" + chr(10)
                + apart + chr(10)) if apart else ""),
        recent=("\nRecent images for this company showed: " + "; ".join(recent)
                + ". Show something different, in a different composition.") if recent else "",
        # No screenshot of the site to place: tried, the site's own form placeholder
        # ("yourcompany.com") and an app subdomain rode into the post image and were refused.
        # Its pictures, one by one, are another matter: see site_pics.
        site_file=_pics_block(pics),
        max_words=40 if w >= h else 34,
        look=_describe(look, palette),
        logo_rule=logo_rule,
        taste=_taste(agent.company_id))

    from app.services.content.asset_generation_service import _STORAGE_ROOT
    best = None     # (rank, asset_id, out, qa, page, idea)
    html, idea = "", ""
    for attempt in range(2):
        html, named = clean_html(_ask(prompt, site_uri if attempt == 0 else "", sheet_uri))
        idea = named or idea
        if "{LOGO}" not in html or "<body" not in html.lower():
            log.info(f"designed page attempt {attempt + 1}: no usable page")
            continue
        asset_id = str(uuid.uuid4())
        out = _STORAGE_ROOT / agent.company_id / f"{asset_id}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        placed, unknown = _place_pics(agent, html.replace("{LOGO}", logo_uri), pics)
        page = _render(placed, out, w, h)
        if page.get("error"):
            log.info(f"designed page: {page['error']}")
            return {}
        lines = [ln for ln in page["lines"] if ln.strip() and ln.strip() != company]
        problems = unsourced_on_card(lines, facts)
        lay = page.get("layout") or {}
        problems += [f"text cut off at the edge of the frame: {t}" for t in lay.get("out") or []]
        problems += [f"text too small to read on a phone: {t}" for t in lay.get("tiny") or []]
        problems += _off_look(look, lay.get("faces") or {}, out) + unknown
        named = [r for r in rivals if any(r.lower() in ln.lower() for ln in page.get("lines") or [])]
        problems += [f"the image names a competitor: {r} - show what sets us apart, never them"
                     for r in named]
        if mark_only and company != "the company" and not any(
                company.lower() in ln.lower() for ln in page.get("lines") or []):
            problems.append(f'the logo is a bare symbol: set "{company}" beside it')
        if not problems:
            try:
                problems += [f"a claim nobody made: {c}" for c in
                             agent.unsourced_claims(" / ".join(lines))
                             if not _labelled(c, labels)]
            except Exception as e:
                log.debug(f"designed page claim check skipped: {e}")
        if problems:
            qa = {"pass": False, "issues": "; ".join(problems), "severity": 10 + len(problems)}
        else:
            allowed = sorted({host for ln in lines for host, _ in _addresses(ln)}
                             | {website} - {""})
            # Shades count: a dark ground made from the brand's purple was refused as "not
            # the brand's colours" by a reader holding the exact hex list.
            shades = palette + ["or a darker or lighter shade of any of these"] if palette else []
            qa = _check(agent, str(out), lines, page.get("headline") or "", palette=shades,
                        website=" or ".join(allowed), trusted_texts=True, logo_corner=False)
            if qa.get("pass") is None:
                qa = {"pass": True, "issues": "", "flaws": "", "severity": 0,
                      "notes": "read-back unavailable; words set by code and checked"}
        log.info(f"designed page attempt {attempt + 1}: pass={qa.get('pass')} "
                 f"{qa.get('issues')} {qa.get('flaws') or ''} | idea: {idea}")
        flaws = [f for f in str(qa.get("flaws") or "").split("; ") if f.strip()]
        rank = (int(qa.get("severity") or 0), len(flaws))
        if best is None or rank < best[0]:
            best = (rank, asset_id, out, qa, page, idea)
        if qa.get("pass") is True and not flaws:
            break
        wrong = [p for p in str(qa.get("issues") or "").split("; ")
                 + str(qa.get("flaws") or "").split("; ") if p.strip()]
        prompt = _FIX.format(platform=platform, company=company, w=w, h=h,
                             look=_describe(look, palette),
                             problems="\n".join(f"- {p}" for p in wrong) or "- unreadable",
                             content=(content or headline)[:1500], html=html[:30000])
    if best is None:
        return {}
    _, asset_id, out, qa, page, idea = best
    if qa.get("pass") is not True:
        return {"success": False, "qa_pass": False, "qa_issues": qa.get("issues") or ""}
    agent._assets._save_to_db(
        asset_id=asset_id, company_id=agent.company_id, asset_type="image",
        prompt=(page.get("headline") or headline)[:500],
        full_prompt=f"designed page / {idea}"[:1000],
        platform=platform, style="designed-page", dimensions=f"{w * 2}x{h * 2}",
        file_path=str(out), agent_role=getattr(agent, "ROLE", ""),
        department_id=getattr(agent, "_dept_id", None),
        tags=["branded", "designed-page"])
    return {"success": True, "asset_id": asset_id, "file_path": str(out),
            "headline": page.get("headline") or headline, "idea": idea,
            "texts": page.get("lines") or [], "qa_pass": True, "qa_issues": "",
            "qa_notes": qa.get("notes") or "", "art_direction": "designed-page"}
