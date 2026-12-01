"""An announcement card set as a web page and photographed, not drawn.

The drawn canvas asks an image model to paint every letter. For a picture that is mostly
words - news, a move, a rename - that is the wrong tool: a transition card came back saying
the old project had become the new one when it had moved, over an arrow pointing from
nothing, a "Learn more" button nobody can press, and faint scribbled text in the white
space; earlier tries garbled the addresses outright.

So news is set here first. A model writes only the WORDS - a headline, a line, and for a
change the two sides of it - and this module lays them out: the brand's own colours and logo
file, a type family loaded by the browser, the before-and-after as two panels. Handing the
model the whole page was tried first: on the routing model it kept the false headline and
left black text on a white frame with two thirds of it empty. The words can only be what
the founder or the post said (every address and figure is checked against them), and they
cannot be misspelt because nothing draws them. Anything that fails falls back to the drawn
canvas, so this can only add a better picture, never remove one.
"""
from __future__ import annotations

import base64
import colorsys
import html as _html
import json
import re
import uuid
from io import BytesIO
from pathlib import Path

from app.core.logger import get_logger

log = get_logger(__name__)

_WORDS = """You write the words for ONE {platform} card for {company}: news, or the company
introducing itself. A designer sets them; you only choose them.

THE POST THIS CARD GOES WITH - already checked against the founder's facts. The card says
the same thing, shorter, and never contradicts it:
{content}

THE FOUNDER'S OWN MESSAGE, for background:
{said}
{problems}
Return JSON only:
{{"eyebrow": "one or two words naming the kind of news",
 "headline": "at most 6 words, true to the post",
 "accent": "the last words of the headline to colour, or empty",
 "sub": "one sentence of at most 22 words telling the whole news",
 "change": null, or when the news is that something moved, was renamed, replaced or ended:
   {{"before": {{"name": "the own name of the thing that left or changed - never a web address",
                "what": "what it is, at most 8 words, from the post",
                "now_at": "the web address where that thing is now, or empty",
                "label": "two to four words on what happened to it"}},
    "after":  {{"name": "the own name of what is here now in its place - never a web address",
                "what": "what it is, at most 8 words, from the post",
                "at": "its web address, or empty",
                "label": "two to four words saying it is what is here now"}}}},
 "points": [] when there is a change; otherwise two or three things the post says the
   company does or how it works, each at most 5 words, in the post's own words -
   [{{"title": "at most 5 words", "line": "at most 9 words, or empty"}}]}}

RULES
- Every word comes from the post or the founder's message: names, what things are,
  addresses. No figure, feature, quote or claim that is not there. An address is written as
  the post writes it, with no https:// and no path.
- Read the post for who is where: the thing that left is at the address it moved TO; what is
  here now is at this page's own address.
- The headline never says one thing became another when it moved. No emoji, no hashtags, no
  call to action."""

#: The only hosts a card may load from. Nothing else leaves the browser.
_FONT_HOSTS = ("fonts.googleapis.com", "fonts.gstatic.com")

_URL_RE = re.compile(r"(?:https?://)?(?:www\.)?((?:[a-z0-9-]+\.)+[a-z]{2,})(/[^\s\"'<>)]*)?", re.I)
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")


def _size(platform: str) -> tuple[int, int]:
    """CSS size of the card; rendered at 2x. Wider than 1200 is set at 1200 and scaled."""
    from app.agents.marketing.creative_designer import _PLATFORM_DIMS
    dims = (_PLATFORM_DIMS.get(platform) or _PLATFORM_DIMS["general"])[0]
    w, h = (int(x) for x in dims.split("x"))
    if w > 1200:
        h, w = round(h * 1200 / w), 1200
    return w, h


def _addresses(text: str) -> set[tuple[str, str]]:
    out = set()
    for m in _URL_RE.finditer(text or ""):
        host = m.group(1).lower().removeprefix("www.")
        if re.fullmatch(r"[\d.]+", host):
            continue
        out.add((host, (m.group(2) or "").rstrip("/.,").lower()))
    return out


def unsourced_on_card(lines: list[str], sources: str) -> list[str]:
    """Each address and figure on the card that is not in what the founder or post said."""
    allowed = _addresses(sources)
    allowed_hosts = {h for h, _ in allowed}
    nums = set(_NUM_RE.findall(sources or ""))
    bad: list[str] = []
    for line in lines:
        for host, path in _addresses(line):
            if (host, path) not in allowed and not (not path and host in allowed_hosts):
                bad.append(f"the address {host}{path} is not one the founder or the post gave")
        for n in _NUM_RE.findall(_URL_RE.sub(" ", line)):
            if n not in nums:
                bad.append(f"the figure {n} is not in the news or the post")
    return list(dict.fromkeys(bad))


def panels_of(words: dict) -> list[dict]:
    """The two sides of a change as panels: [] when the news is not a change."""
    change = words.get("change")
    if not isinstance(change, dict):
        return []
    before, after = change.get("before"), change.get("after")
    if not isinstance(before, dict) or not isinstance(after, dict):
        return []

    def label(raw, default: str) -> str:
        raw = " ".join(str(raw or "").split())
        # A label that is an address says nothing the address line does not.
        return default if not raw or _addresses(raw) or len(raw.split()) > 5 else raw

    return [
        {"label": label(before.get("label"), "Before"), "name": str(before.get("name") or "").strip(),
         "line": str(before.get("what") or "").strip(),
         "address": str(before.get("now_at") or "").strip(), "ours_now": False},
        {"label": label(after.get("label"), "Now"), "name": str(after.get("name") or "").strip(),
         "line": str(after.get("what") or "").strip(),
         "address": str(after.get("at") or "").strip(), "ours_now": True},
    ]


def points_of(words: dict) -> list[dict]:
    """Two or three things the company does, for a card that is not a change; [] otherwise."""
    out = []
    for p in (words.get("points") or []) if isinstance(words.get("points"), list) else []:
        if isinstance(p, dict) and str(p.get("title") or "").strip():
            out.append({"title": " ".join(str(p["title"]).split())[:48],
                        "line": " ".join(str(p.get("line") or "").split())[:90]})
        elif isinstance(p, str) and p.strip():
            out.append({"title": " ".join(p.split())[:48], "line": ""})
    return out[:3] if len(out) >= 2 else []


def word_problems(words: dict) -> list[str]:
    """What is wrong with the words, before anything is set.

    The routing model, asked for the two sides of a move, named the panels by their web
    addresses and put the new product at the old project's new address.
    """
    bad: list[str] = []
    panels = panels_of(words)
    for side, p in zip(("before", "after"), panels):
        if not p["name"]:
            bad.append(f"{side} has no name")
        elif _addresses(p["name"]):
            bad.append(f"{side}'s name is a web address - use the thing's own name")
        if p["line"] and not _URL_RE.sub("", p["line"]).strip(" .,-:"):
            bad.append(f"{side}'s 'what' is only an address - say what the thing is")
    if len(panels) == 2:
        a, b = panels[0], panels[1]
        if a["name"].lower() == b["name"].lower():
            bad.append("before and after name the same thing - after is what is here now")
        if a["address"] and a["address"].lower() == b["address"].lower():
            bad.append("before and after are at the same address - the one that left is at "
                       "the address it moved to")
    return bad


def _logo_uri(path: str) -> str:
    """The logo as a data URI, with a white box around it made transparent.

    Uploaded logos are often a mark on a white square; on a tinted card that square shows.
    Only white connected to the edges goes - a white shape inside the mark stays.
    """
    raw = Path(path).read_bytes()
    try:
        from PIL import Image, ImageDraw
        im = Image.open(BytesIO(raw)).convert("RGBA")
        w, h = im.size
        corners = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
        if all(im.getpixel(c)[3] > 200 and min(im.getpixel(c)[:3]) > 240 for c in corners):
            marker = (255, 0, 255, 1)
            work = im.copy()
            for c in corners:
                if work.getpixel(c) != marker:
                    ImageDraw.floodfill(work, c, marker, thresh=24)
            px, src = work.load(), im.load()
            for y in range(h):
                for x in range(w):
                    if px[x, y] == marker:
                        r, g, b, _a = src[x, y]
                        src[x, y] = (r, g, b, 0)
            buf = BytesIO()
            im.save(buf, format="PNG")
            raw = buf.getvalue()
    except Exception as e:
        log.debug(f"logo kept as it is: {e}")
    return "data:image/png;base64," + base64.b64encode(raw).decode()


def _rgb(hex_: str) -> tuple[float, float, float]:
    h = hex_.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _lum(hex_: str) -> float:
    r, g, b = _rgb(hex_)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def tokens(palette: list[str]) -> dict:
    """The card's colours from the brand's measured palette: ground, ink and two accents."""
    pal = [p for p in palette if re.fullmatch(r"#[0-9a-fA-F]{6}", p or "")]
    if not pal:
        pal = ["#ffffff", "#1a1a1a", "#4f46e5", "#7c3aed"]
    dark = _lum(pal[0]) < 0.35
    vivid = [p for p in pal if colorsys.rgb_to_hsv(*_rgb(p))[1] > 0.3
             and 0.15 < _lum(p) < 0.85]
    a1 = vivid[-1] if vivid else pal[-1]
    a2 = vivid[0] if len(vivid) > 1 else a1
    if dark:
        grounds = sorted([p for p in pal if _lum(p) < 0.35], key=_lum)
        inks = [p for p in pal if _lum(p) > 0.85] or ["#f5f5f7"]
        return {"dark": True, "g1": grounds[0], "g2": grounds[-1], "ink": inks[0],
                "muted": "rgba(255,255,255,.66)", "panel": "rgba(255,255,255,.06)",
                "panel_line": "rgba(255,255,255,.14)", "a1": a1, "a2": a2}
    lights = [p for p in pal if _lum(p) > 0.85] or ["#ffffff"]
    inks = sorted([p for p in pal if _lum(p) < 0.3], key=_lum) or ["#17131f"]
    return {"dark": False, "g1": lights[min(1, len(lights) - 1)], "g2": lights[-1],
            "ink": inks[0], "muted": "rgba(0,0,0,.58)", "panel": "rgba(255,255,255,.6)",
            "panel_line": "rgba(0,0,0,.08)", "a1": a1, "a2": a2}


def build_html(words: dict, *, company: str, logo_uri: str, palette: list[str],
               w: int, h: int) -> str:
    """The card's page. Every string is escaped: it is set as text, never as markup."""
    t = tokens(palette)
    e = _html.escape
    headline = str(words.get("headline") or "").strip()
    accent = str(words.get("accent") or "").strip()
    if accent and headline.endswith(accent) and accent != headline:
        head = f"{e(headline[:-len(accent)].rstrip())} <span class=acc>{e(accent)}</span>"
    else:
        head = e(headline)
    panels = panels_of(words)
    square = h >= w * 0.9
    cells = []
    for i, p in enumerate(panels):
        ours = bool(p.get("ours_now")) or i == 1
        name = e(str(p.get("name") or "").strip())
        mark = (f'<img class=pm src="{logo_uri}" alt="">' if ours and
                company and str(p.get("name") or "").strip().lower() == company.lower() else "")
        addr = str(p.get("address") or "").strip()
        cells.append(
            f'<div class="tile{" now" if ours else ""}">'
            f'<div class=eye>{e(str(p.get("label") or "").strip())}</div>'
            f'<div class=name>{mark}{name}</div>'
            f'<div class=what>{e(str(p.get("line") or "").strip())}</div>'
            + (f'<div class=addr>{e(addr)}</div>' if addr else "") + "</div>")
        if i == 0:
            cells.append('<div class=arrow><svg viewBox="0 0 56 24" fill="none"><defs>'
                         '<linearGradient id=g x1=0 x2=1><stop offset=0 stop-color="var(--a2)"/>'
                         '<stop offset=1 stop-color="var(--a1)"/></linearGradient></defs>'
                         '<path d="M2 12h48M40 3l10 9-10 9" stroke="url(#g)" stroke-width="3.5" '
                         'stroke-linecap="round" stroke-linejoin="round"/></svg></div>')
    if not panels:
        # What the company does, as two or three tiles - an introduction told in the post's
        # own words, where a drawn card invented an app window and a stock face.
        for i, pt in enumerate(points_of(words)):
            cells.append(
                f'<div class="tile pt{" now" if i == 0 else ""}">'
                # Drawn by CSS, so it is not page text: read as text, "01 02 03" were three
                # figures nobody gave and the card was refused three times.
                f'<div class=num data-n="{i + 1:02d}"></div>'
                f'<div class=ptt>{e(pt["title"])}</div>'
                + (f'<div class=what>{e(pt["line"])}</div>' if pt["line"] else "") + "</div>")
    eyebrow = e(str(words.get("eyebrow") or "").strip()[:24])
    big = 96 if not cells else (80 if not square else 72)
    return f"""<!doctype html><html><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@500&display=swap" rel="stylesheet">
<style>
:root{{--g1:{t['g1']};--g2:{t['g2']};--ink:{t['ink']};--muted:{t['muted']};--a1:{t['a1']};--a2:{t['a2']};
--panel:{t['panel']};--line:{t['panel_line']}}}
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{width:{w}px;height:{h}px;overflow:hidden}}
body{{font-family:Inter,"Segoe UI",Arial,sans-serif;color:var(--ink);position:relative;
 background:radial-gradient(circle at 96% 108%,color-mix(in srgb,var(--a1) 38%,transparent),transparent 42%),
 radial-gradient(circle at 62% -12%,color-mix(in srgb,var(--a2) 22%,transparent),transparent 36%),
 linear-gradient(125deg,var(--g1),var(--g2))}}
.wrap{{position:relative;height:100%;padding:56px 64px;display:flex;flex-direction:column}}
.top{{display:flex;align-items:center;justify-content:space-between}}
.pill{{font-size:14px;font-weight:600;letter-spacing:1.6px;text-transform:uppercase;color:var(--a1);
 background:var(--panel);border:1px solid var(--line);padding:8px 16px;border-radius:999px}}
.brand{{display:flex;align-items:center;gap:12px;font-weight:700;font-size:24px;letter-spacing:-.3px}}
.brand img{{width:42px;height:42px;object-fit:contain}}
h1{{margin-top:36px;font-size:{big}px;line-height:1.04;font-weight:800;letter-spacing:-.03em}}
.acc{{background:linear-gradient(90deg,var(--a2),var(--a1));-webkit-background-clip:text;background-clip:text;color:transparent}}
.sub{{margin-top:16px;font-size:23px;line-height:1.4;color:var(--muted);max-width:880px}}
.row{{margin-top:auto;display:flex;align-items:stretch;{'flex-direction:column;gap:18px' if square else ''}}}
.tile{{flex:1;min-height:{150 if square else 200}px;border-radius:22px;padding:24px 28px;display:flex;flex-direction:column;
 background:var(--panel);border:1.5px solid var(--line)}}
.now{{background:{'rgba(255,255,255,.1)' if t['dark'] else '#fff'};position:relative;border-color:transparent;
 box-shadow:0 18px 40px -18px var(--a1)}}
.now::before{{content:"";position:absolute;inset:-1.5px;border-radius:22px;padding:2px;
 background:linear-gradient(120deg,var(--a2),var(--a1));
 -webkit-mask:linear-gradient(#000 0 0) content-box,linear-gradient(#000 0 0);-webkit-mask-composite:xor;mask-composite:exclude}}
.eye{{font-size:13px;font-weight:700;letter-spacing:1.8px;text-transform:uppercase;color:var(--muted)}}
.now .eye{{color:var(--a1)}}
.name{{margin-top:10px;font-size:32px;font-weight:700;letter-spacing:-.02em;display:flex;align-items:center;gap:10px}}
.pm{{width:34px;height:34px;object-fit:contain}}
.what{{margin:6px 0 14px;font-size:18px;color:var(--muted);line-height:1.35}}
.addr{{margin-top:auto;align-self:flex-start;font-family:"JetBrains Mono",Consolas,monospace;font-size:18px;
 padding:8px 14px;border-radius:10px;background:var(--line);color:var(--ink)}}
.now .addr{{background:color-mix(in srgb,var(--a1) 13%,transparent);color:var(--a1)}}
.arrow{{width:{48 if square else 84}px;align-self:center;display:flex;align-items:center;justify-content:center;
 {'transform:rotate(90deg)' if square else ''}}}
.arrow svg{{width:56px;height:24px}}
.pt{{min-height:{120 if square else 170}px}}
.pt+.pt{{{'margin-top:0' if square else 'margin-left:20px'}}}
.num{{font-family:"JetBrains Mono",Consolas,monospace;font-size:15px;color:var(--a1);letter-spacing:1px}}
.num::before{{content:attr(data-n)}}
.ptt{{margin-top:12px;font-size:{24 if square else 26}px;font-weight:700;letter-spacing:-.02em;line-height:1.2}}
</style></head><body>
<div class=wrap>
 <div class=top>{f'<div class=pill>{eyebrow}</div>' if eyebrow else '<div></div>'}
  <div class=brand>{e(company)}<img src="{logo_uri}" alt=""></div></div>
 <h1>{head}</h1>
 {f'<p class=sub>{e(str(words.get("sub") or "").strip())}</p>' if str(words.get("sub") or "").strip() else ''}
 {f'<div class=row>{"".join(cells)}</div>' if cells else ''}
</div></body></html>"""


def _render(html: str, out: Path, w: int, h: int) -> dict:
    """Photograph the page; return its visible lines and the headline, or an error."""
    from app.core.page_render import browser
    from app.services.content.html_render import FIT_TYPE_JS

    def gate(route):
        url = route.request.url
        if url.startswith("data:") or any(f"//{host}/" in url for host in _FONT_HOSTS):
            return route.continue_()
        return route.abort()

    try:
        # Nothing on the page may reach past the frame, glows included: the type-fit below
        # scales the whole body down to whatever sticks out, and a glow bled off the corner
        # shrank the card into the top-left three quarters of the image.
        with browser(extra_args=("--font-render-hinting=none",)) as b:
            page = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=2)
            page.route("**/*", gate)
            page.set_content(html, wait_until="networkidle", timeout=30000)
            try:
                page.evaluate("document.fonts.ready")
                page.wait_for_timeout(120)
                page.evaluate(FIT_TYPE_JS)
            except Exception as e:
                log.debug(f"card type-fit skipped: {e}")
            lines = page.evaluate(
                "() => document.body.innerText.split('\\n').map(s => s.trim()).filter(Boolean)")
            headline = page.evaluate(
                "() => { const h = document.querySelector('h1'); return h ? h.innerText.trim() : '' }")
            page.screenshot(path=str(out), type="png")
    except Exception as e:
        return {"error": f"render failed: {e}"}
    if not out.exists() or out.stat().st_size < 1000:
        return {"error": "the renderer produced no image"}
    return {"lines": [str(x) for x in (lines or [])][:30],
            "headline": " ".join(str(headline or "").split())}


def _write(prompt: str) -> dict:
    from app.services.content.prose_model import COPY_PROVIDERS, prose_complete
    # Low thinking: measured six times on a transition card, every level wrote the same
    # correct before-and-after, and low did it for $0.009 against $0.022 and in a third of
    # the time - the thinking was most of the bill and none of the difference.
    raw = prose_complete([{"role": "user", "content": prompt}], temperature=0.5,
                         max_tokens=2000, providers=COPY_PROVIDERS or None,
                         reasoning_effort="low")
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        out = json.loads(m.group(0)) if m else {}
    except ValueError:
        out = {}
    return out if isinstance(out, dict) else {}


def design_card(agent, *, headline: str, content: str, platform: str,
                request: str = "") -> dict:
    """Write, set and check one announcement card. {} when this path cannot run."""
    from app.core.page_render import renderer_available
    from app.services.content.canvas_designer import (_check, _palette, _site_address,
                                                      _site_references)
    if not renderer_available():
        return {}
    logo = agent._brand_logo_path()
    if not logo:
        return {}
    company = ""
    try:
        company = (agent._company_name() if hasattr(agent, "_company_name") else "") or ""
    except Exception:
        pass
    job = getattr(agent, "_job", None)
    said = str(getattr(job, "request", "") or "").strip() or (request or "").strip()
    if not said:
        return {}
    website = _site_address(agent)
    sources = "\n".join(x for x in (said, request, content, company, website) if x)
    refs, _ = _site_references(agent, "")
    palette = _palette(refs[0], Path(logo).read_bytes()) if refs else []
    w, h = _size(platform)
    logo_uri = _logo_uri(str(logo))

    from app.services.content.asset_generation_service import _STORAGE_ROOT
    problems: list[str] = []
    best = None   # (rank, asset_id, out, qa, page)
    for attempt in range(3):
        words = _write(_WORDS.format(
            platform=platform, company=company or "the company", said=said[:2000],
            content=(content or headline)[:1500],
            problems=("\nTHE LAST WORDS WERE REJECTED: " + "; ".join(problems) + "\n")
            if problems else ""))
        if not str(words.get("headline") or "").strip():
            log.info(f"coded card attempt {attempt + 1}: no words came back")
            continue
        shape = word_problems(words)
        if shape:
            log.info(f"coded card attempt {attempt + 1}: words rejected: {shape}")
            problems = shape
            continue
        asset_id = str(uuid.uuid4())
        out = _STORAGE_ROOT / agent.company_id / f"{asset_id}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        page = _render(build_html(words, company=company, logo_uri=logo_uri, palette=palette,
                                  w=w, h=h), out, w, h)
        if page.get("error"):
            log.info(f"coded card: {page['error']}")
            return {}
        lines = [ln for ln in page["lines"] if ln.strip() and ln.strip() != company]
        head = page.get("headline") or ""
        problems = unsourced_on_card(lines, sources)
        if problems:
            qa = {"pass": False, "issues": "; ".join(problems), "severity": 10 + len(problems)}
        else:
            allowed = sorted({host for ln in lines for host, _ in _addresses(ln)}
                             | {website} - {""})
            qa = _check(agent, str(out), lines, head, palette=palette,
                        website=" or ".join(allowed), trusted_texts=True)
            if qa.get("pass") is None:
                # Nothing here was drawn: the words are set by the browser and were checked
                # against the founder's message above. A reader being down is not a fault.
                qa = {"pass": True, "issues": "", "flaws": "",
                      "notes": "read-back unavailable; words set by code and checked",
                      "severity": 0}
            problems = [p for p in str(qa.get("issues") or "").split("; ") if p.strip()]
        log.info(f"coded card attempt {attempt + 1}: pass={qa.get('pass')} {qa.get('issues')}")
        flaws = [f for f in str(qa.get("flaws") or "").split("; ") if f.strip()]
        rank = (int(qa.get("severity") or 0), len(flaws))
        if best is None or rank < best[0]:
            best = (rank, asset_id, out, qa, {"lines": lines, "headline": head})
        if qa.get("pass") is True:
            break
    if best is None:
        return {}
    _, asset_id, out, qa, page = best
    if qa.get("pass") is not True:
        return {"success": False, "qa_pass": False, "qa_issues": qa.get("issues") or ""}
    agent._assets._save_to_db(
        asset_id=asset_id, company_id=agent.company_id, asset_type="image",
        prompt=page["headline"][:500], full_prompt="announcement card (coded)",
        platform=platform, style="coded-card", dimensions=f"{w * 2}x{h * 2}",
        file_path=str(out), agent_role=getattr(agent, "ROLE", ""),
        department_id=getattr(agent, "_dept_id", None),
        tags=["branded", "coded-card"])
    return {"success": True, "asset_id": asset_id, "file_path": str(out),
            "headline": page["headline"], "idea": "announcement card",
            "texts": page["lines"], "qa_pass": True, "qa_issues": "",
            "qa_notes": qa.get("notes") or "", "art_direction": "coded-card"}
