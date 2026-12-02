"""
A social creative designed as a whole canvas, the way a person designs one.

The composer this sits in front of places words on one half of a fixed frame and asks an
image model for a picture to put in the other half. A picture can only be a metaphor that
way - a rack of modules standing for "AI employees" - and after every rule a metaphor has to
obey (no people, no screens, no text, no glow) what was left read as a server room. A human
designer does something else entirely: decides what the post is FOR, then lays out the whole
frame from the brand's own material - the site's look, its logo, the real parts of its
product - with a few words set large.

Current image models can do that, including the words, when they are briefed like a
designer and shown the brand. So: the designer writes the brief from the product
understanding and the post, the brand's own site and logo go in as references, the model
draws the whole canvas, and a reader checks every word came out exactly as written.

Returns the same shape the composer does, so a failure anywhere falls back to it.
"""

from __future__ import annotations

import base64
import re
import time
import uuid
from pathlib import Path

from app.core.logger import get_logger

log = get_logger(__name__)

#: Site captures are reused for a week: a brand's look does not change daily, and a capture
#: costs a browser launch per section.
_SITE_TTL = 7 * 24 * 3600

#: AN ESCALATION LADDER, NOT A DEFAULT. Pro draws small interface text more reliably and
#: costs several times more per image; flash gets the headline and layout right and
#: occasionally garbles a tiny label - which the read-back check catches. So every canvas
#: is drawn by flash first, and pro is paid for only when flash's attempt failed review.
_FIRST_MODELS = ("gemini-3.1-flash-image", "gemini-3.1-flash-image-preview",
                 "gemini-2.5-flash-image")
_ESCALATE_MODELS = ("gemini-3-pro-image", "gemini-3-pro-image-preview",
                    "gemini-3.1-flash-image")

#: One draw and up to two corrections of the best picture so far; a clean pass stops at once.
#: A full, layered frame has more places for a fault than a lone window, and measured live a
#: single correction sometimes traded one fault for another of the same weight.
_ATTEMPTS = 3

_BRIEF = """You are the senior brand designer for this company, briefing one social
creative. Everything the team knows is above: who buys this, why they need it, what is
real and showable. Think like a designer, not a template:

1. What is this ONE post for, and who is looking at it on their feed? Decide the single
   idea the graphic must land in two seconds.
2. Choose what the frame SHOWS from what is real - the product's own interface, its flow,
   its outputs, its team or characters as the site presents them, a number the evidence
   holds. Draw from `WHAT A PICTURE OR POST CAN HONESTLY SHOW`. A metaphor object is the
   last resort, never the first.
3. Write the words. A headline of at most 7 words that makes someone stop - specific to
   this product, never a slogan that would fit any company. At most one short supporting
   line. Keep words inside the product elements (a message, a button, a label) FEW and
   large enough to read on a phone - three or four short ones, not a screen full of
   interface: small dense text is what comes out garbled, and it was never what made a
   post stop anyone. Every word that will appear goes in `texts`, exactly as it reads.
   The layout adds no words of its own: a badge, button or label it describes carries
   only words that are in `texts`. No offer, duration, price or booking line unless the
   evidence above states it.
4. Make the frame FULL and crafted - never one lone window on an empty ground. A large
   hero surface of the product carries the frame, and several supporting elements are
   layered around and over it at different depths and scales, each one real: the people
   or characters exactly as the site shows them (where and how large it shows them - never
   a figure added to the scene), the product's own icons and status marks, smaller cards
   from its own flow. Few words, many shapes: the richness comes from faces, icons, depth,
   overlap and light - never from more text. Any post, message or paragraph inside the
   product is drawn as wordless placeholder lines.
5. Any page, browser or screen in the frame is this company's own product. Never another
   company's name, logo or web address, and never a placeholder like "yourcompany.com".
   A product screen is the app window itself, with no browser address bar: a web address
   appears only where `texts` has it.
6. Pick the site section whose look and content this frame should borrow from.

Never show a customer name, a result, a metric or a claim the evidence does not hold.

POST THIS IS FOR ({platform}):
{content}

HEADLINE THE WRITER SUGGESTED (use, sharpen or replace): {headline}
{request}
SITE SECTIONS YOU CAN BORROW FROM (by label): {sections}
{taste}

Return JSON: {{"idea": "the one idea, one sentence",
 "headline": "...", "support": "... or empty",
 "layout": "how the canvas is arranged: where the headline sits, what the visual is, what
   each element shows - as specific as a design spec",
 "texts": ["every exact string that appears, headline and support included"],
 "section": "one label from the list, or empty"}}"""

_DRAW = """You are a senior brand designer. Design ONE finished {platform} post graphic for
{company}.

REFERENCES: the first image is {company}'s own website - match its visual language exactly:
its background, colours, type style, corner radii, shadows, spacing and the way it presents
its product and people.{section_note} Take the LOOK from the references, never their
words: copying a sentence off the site into the graphic is a mistake. The last image is {company}'s logo - reproduce it
faithfully and small, with the name beside it, in the TOP-RIGHT corner of the frame.

COLOURS - measured from {company}'s site and logo: {palette}. The light ones are the site's
ground - the background is the first of them (a soft wash between them is fine); the dark one
is its type; the vivid ones are its accents. No colour outside this set.{website_rule}

LAYOUT: {layout}

WORDS - render these exactly, spelled exactly, crisp and legible:
{texts}
Any other word in the frame is a single-word label inside the product (a tab, a status),
real English, spelled correctly and saying nothing factual (no numbers, names or results).
Anything longer - a post, a message, a paragraph - is drawn as wordless placeholder lines:
long text inside a mock-up is what comes out garbled. No badge, button or tag with words
beyond these. Any page or browser shown is {company}'s own, and nowhere in the frame is
another company's name, logo or web address, or a placeholder brand or domain. People
appear only as {company}'s site shows them - never a figure added to the scene.

Composition: a full, layered frame with a clear hierarchy - the headline largest, the
product surface large, and the supporting elements layered around and over it with real
depth (soft shadows, overlap, differing scale), with clear room kept around the headline.
A supporting element is wordless unless it carries one of the words above. Keep every word
and the logo well inside the frame, clear of its edges. Premium and polished, like a launch
graphic from a top software company - rich in craft, not busy with text. No stock
photography, no robots or humanoids, no glowing effects, no invented charts or numbers, no
watermark."""

_CHECK = """Design QA for a finished social graphic. First read EVERY piece of text visible
in the FIRST image, exactly as rendered. Then judge that image.{site_note}

The graphic was meant to contain exactly these strings:
{texts}

Return JSON only: {{"texts_seen": ["each text exactly as rendered"],
 "misspelled_or_garbled": ["any intended string that is wrong, cut off, garbled, or partly
   covered by another element"],
 "bad_extra_text": ["any OTHER text that is garbled, nonsense, misspelled, cut off, or
   states a number, a name or a result - and any company name, logo or web address that is
   not {company}'s own, placeholders like yourcompany.com included. Also list ANY bracketed
   or template placeholder ([Name], {{first_name}}, ___), ANY web address that is not
   exactly {website} - another subdomain, a path, a page or a form included - and ANY
   sentence that is not one of the intended strings: copy written to fill a mock post,
   message or page speaks for {company} in words nobody approved. Short correct interface
   labels are fine - do not list those. Ignore {company}'s name beside its logo."],
 "logo_ok": true|false, "logo_top_right": true|false,
 "colours_match": true|false (are the background and colours from this palette: {palette}?),
 "finish": "ready" when it could go out as it is; "small_flaw" when a designer would tidy a
   detail but nothing in it is false, broken or off-brand; "unfinished" when a viewer would
   see it as broken or amateur,
 "issues": ["for small_flaw or unfinished: each thing a designer would change, short and
   concrete"]}}"""

#: A RETRY CORRECTS THE PICTURE IT HAS, IT DOES NOT DRAW ANOTHER. Told "fix exactly that; keep
#: everything else" without being shown the first version, the model drew a new frame each time
#: with new faults of its own - measured on two live runs, every retry traded one fault for a
#: different one and neither picture shipped.
_FIX = """The FIRST image is a {platform} post graphic for {company} that is almost ready.
Return the same graphic - same layout, headline, colours, logo and composition - with only
these corrected:
{problems}

Any text named above that is not one of the words below is taken OUT, not repaired: its
place is filled by a wordless element of the same size (placeholder lines, an icon, an
avatar) - never rewritten, re-spelled or replaced with other words. A logo or address named
above is removed the same way. Words that must read exactly as written:
{texts}
Colours stay within {palette}. {company}'s logo stays small in the top-right corner. The other
images are {company}'s site and logo, for reference only.{website_rule}"""


def _fit_canvas(path: str, platform: str) -> None:
    """Bring a designed canvas to the platform's shape WITHOUT cutting its content.

    The model draws 16:9 and LinkedIn is 1.91:1, and the usual centre-crop took the top and
    bottom 3.5% - which is where a designed frame puts its logo and its button: one came
    back with the Approve button sliced in half. A designed canvas sits on its ground, so
    the missing width is added as more of that ground instead: each edge carried outward,
    so a soft wash continues as the same wash. The test is whether anything is drawn AT the
    edge, not whether the edge is one colour - a brand's gradient ground is not flat, and
    read as "not flat" it was cropped and the top-right logo lost its top. Only a frame with
    content running into its edges (a photograph to the border) is cropped, as before.
    """
    from PIL import Image
    from app.agents.marketing.creative_designer import _PLATFORM_DIMS
    dims = _PLATFORM_DIMS.get(platform, (None,))[0]
    if not dims:
        return
    # Twice the platform size, as the composer renders: type this dense is soft at 1x.
    tw, th = (int(v) * 2 for v in dims.split("x"))
    with Image.open(path) as im:
        im = im.convert("RGB")
    w, h = im.size
    want = tw / th
    if abs(w / h - want) < 0.01:
        im.resize((tw, th), Image.LANCZOS).save(path, "PNG")
        return
    widen = w / h < want

    def bare(line: list) -> bool:
        """Nothing drawn along this edge: neighbouring pixels a few apart barely differ."""
        step = 6
        return all(sum(abs(a - b) for a, b in zip(p, q)) <= 18
                   for p, q in zip(line, line[step:]))
    if widen:
        edges = [[im.getpixel((x, y)) for y in range(0, h, 2)] for x in (0, w - 1)]
    else:
        edges = [[im.getpixel((x, y)) for x in range(0, w, 2)] for y in (0, h - 1)]
    if all(bare(e) for e in edges):
        if widen:
            canvas = Image.new("RGB", (round(h * want), h))
            left = (canvas.width - w) // 2
            right = canvas.width - w - left
            canvas.paste(im, (left, 0))
            if left:
                canvas.paste(im.crop((0, 0, 1, h)).resize((left, h)), (0, 0))
            if right:
                canvas.paste(im.crop((w - 1, 0, w, h)).resize((right, h)), (left + w, 0))
        else:
            canvas = Image.new("RGB", (w, round(w / want)))
            top = (canvas.height - h) // 2
            bottom = canvas.height - h - top
            canvas.paste(im, (0, top))
            if top:
                canvas.paste(im.crop((0, 0, w, 1)).resize((w, top)), (0, 0))
            if bottom:
                canvas.paste(im.crop((0, h - 1, w, h)).resize((w, bottom)), (0, top + h))
        canvas.resize((tw, th), Image.LANCZOS).save(path, "PNG")
        return
    if w / h > want:
        nw = round(h * want)
        im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else:
        nh = round(w / want)
        im = im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    im.resize((tw, th), Image.LANCZOS).save(path, "PNG")


def _taste(company_id: str) -> str:
    """The founder's verdicts on past images - see design_feedback_service."""
    try:
        from app.services.content.design_feedback_service import prompt_block
        return prompt_block(company_id)
    except Exception:
        return ""


def _aspect_for(platform: str) -> str:
    from app.agents.marketing.creative_designer import _PLATFORM_DIMS
    return (_PLATFORM_DIMS.get(platform) or ("", "16:9"))[1]


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _site_references(agent, section_label: str) -> tuple[list[bytes], str]:
    """The site's hero, plus the chosen section when it is a different one."""
    from app.services.content.asset_generation_service import _STORAGE_ROOT
    site = ""
    try:
        site = (agent._company_website() or "").strip()
    except Exception:
        pass
    if not site:
        return [], ""
    base = _STORAGE_ROOT / agent.company_id / "brand"
    base.mkdir(parents=True, exist_ok=True)
    hero = base / "site_hero.png"
    refs: list[bytes] = []
    sections: list = []
    if not hero.exists() or time.time() - hero.stat().st_mtime > _SITE_TTL:
        cap = agent._assets.capture_site(site, hero, width=1440, height=900)
        sections = cap.get("sections") or []
        if sections:
            (base / "site_sections.txt").write_text(
                "\n".join(f"{s.get('label')}\t{s.get('selector')}" for s in sections),
                encoding="utf-8")
    if hero.exists():
        refs.append(hero.read_bytes())
    if not sections and (base / "site_sections.txt").exists():
        for line in (base / "site_sections.txt").read_text(encoding="utf-8").splitlines():
            label, _, sel = line.partition("\t")
            sections.append({"label": label, "selector": sel})
    note = ""
    chosen = next((s for s in sections if section_label and
                   _norm(s.get("label")) == _norm(section_label)), None)
    if chosen and chosen.get("selector"):
        slug = re.sub(r"[^a-z0-9]+", "-", _norm(chosen["label"]))[:40] or "section"
        shot = base / f"site_{slug}.png"
        if not shot.exists() or time.time() - shot.stat().st_mtime > _SITE_TTL:
            agent._assets.capture_site(site, shot, width=1440, height=900,
                                       selector=chosen["selector"])
        if shot.exists():
            refs.append(shot.read_bytes())
            note = (" The second image is the section of the site this post draws from - "
                    "borrow its content and presentation.")
    return refs, note


def _hex(css: str) -> str:
    """'rgb(250, 246, 239)' -> '#faf6ef'; '' for anything transparent or unreadable."""
    m = re.match(r"rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)(?:[,\s/]+([\d.]+))?", css or "")
    if not m or (m.group(4) is not None and float(m.group(4)) < 0.5):
        return ""
    return "#" + "".join(f"{int(m.group(i)):02x}" for i in (1, 2, 3))


def site_look(agent) -> dict:
    """The site's own ground, ink, accents and typefaces, read off the live page.

    The brand kit is often missing them - one company's had six accents, no ground and no
    typeface, so a designed post came back on a dark ground in a face the site never uses,
    beside a cream site set in DM Sans. Read as a visitor's browser paints it, kept a week.
    {} when the page cannot be read; the caller falls back to the brand kit.
    """
    import json as _json
    from app.services.content.asset_generation_service import _STORAGE_ROOT
    site = ""
    try:
        site = (agent._company_website() or "").strip()
    except Exception:
        pass
    if not site:
        return {}
    cache = _STORAGE_ROOT / agent.company_id / "brand" / "site_look.json"
    try:
        if cache.exists() and time.time() - cache.stat().st_mtime < _SITE_TTL:
            return _json.loads(cache.read_text(encoding="utf-8"))
    except Exception:
        pass
    from app.core.page_render import render_page
    got = render_page(site if site.startswith("http") else "https://" + site,
                      surface=True, wait_ms=6000) or {}
    s = got.get("surface") or {}
    if not s:
        return {}
    ground = _hex(s.get("body")) or _hex(s.get("root")) or next(
        (h for h in map(_hex, s.get("bg") or []) if h), "")
    inks = [h for h in map(_hex, s.get("fg") or []) if h and h != ground]

    def vivid(h: str) -> bool:
        import colorsys
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
        return colorsys.rgb_to_hsv(r, g, b)[1] > 0.35
    accents = [h for h in dict.fromkeys([*map(_hex, s.get("fg") or []), *map(_hex, s.get("bg") or [])])
               if h and vivid(h)]
    def lum(h: str) -> float:
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    muted = next((h for h in inks[1:] if 0.15 < lum(h) < 0.65 and not vivid(h)), "")
    look = {"ground": ground, "ink": inks[0] if inks else "",
            "muted": muted, "accents": accents[:3],
            "fonts": [f for f in (s.get("font") or []) if f][:3]}
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(_json.dumps(look), encoding="utf-8")
    except Exception:
        pass
    return look


def site_section_labels(agent) -> list[str]:
    from app.services.content.asset_generation_service import _STORAGE_ROOT
    f = _STORAGE_ROOT / agent.company_id / "brand" / "site_sections.txt"
    if not f.exists():
        _site_references(agent, "")
    if not f.exists():
        return []
    return [ln.partition("\t")[0] for ln in f.read_text(encoding="utf-8").splitlines()
            if ln.strip()][:12]


def _ranked_colours(image_bytes: bytes) -> list[tuple[int, int, int]]:
    """Every colour an image uses, most pixels first. Transparent pixels are not a colour."""
    from io import BytesIO
    from PIL import Image
    try:
        im = Image.open(BytesIO(image_bytes)).convert("RGBA")
        im.thumbnail((360, 360))
        ground = Image.new("RGBA", im.size, (0, 0, 0, 0))
        alpha = im.getchannel("A")
        opaque = Image.composite(im, ground, alpha.point(lambda a: 255 if a > 200 else 0))
        q = opaque.convert("RGB").quantize(colors=48, method=Image.Quantize.MEDIANCUT)
        seen = q.convert("RGB")
        keep_mask = alpha.point(lambda a: 1 if a > 200 else 0)

        def pixels(img):   # Pillow 12 renamed getdata; the server and this laptop differ
            return (getattr(img, "get_flattened_data", None) or img.getdata)()
        mask = list(pixels(keep_mask))
        counts: dict[tuple, int] = {}
        for px, keep in zip(pixels(seen), mask):
            if keep:
                counts[px] = counts.get(px, 0) + 1
    except Exception as e:
        log.debug(f"colours unavailable: {e}")
        return []
    return [rgb for rgb, _n in sorted(counts.items(), key=lambda kv: -kv[1])]


def _palette(site_bytes: bytes, logo_bytes: bytes | None = None, *,
             grounds: int = 3, accents: int = 3) -> list[str]:
    """The brand's colours as hex - measured, not described. In the order a brand is built:
    its ground (the background first), its type, its accents.

    Told in words to "match the site's colours", the image model drew a teal ground for a
    cream-and-lavender brand; a palette in numbers is something it follows and the check can
    hold it to.

    Two sources, because each holds part of the brand. The site's own pixels give the ground
    and the type - but a calm site is almost all ground (the Agentra hero is under 0.2%
    saturated pixels), so its accent never makes the top colours. The logo is where the
    accent lives. Each role gets its own slots: ranked only by use, four light shades of the
    ground filled the list and the type colour fell off it. Near-identical shades are folded
    so every slot differs."""
    import colorsys

    def hsv(rgb):
        return colorsys.rgb_to_hsv(*(c / 255 for c in rgb))

    def distinct(rgb, chosen, gap):
        return all(sum(abs(a - b) for a, b in zip(rgb, o)) > gap for o in chosen)

    def vivid(rgb):
        _h, s, v = hsv(rgb)
        return s > 0.35 and v > 0.3

    site = _ranked_colours(site_bytes) if site_bytes else []
    logo = _ranked_colours(logo_bytes) if logo_bytes else []
    out: list[tuple] = []
    for rgb in site:                                    # ground: the light colours, most used
        if len(out) >= grounds:
            break
        if hsv(rgb)[2] > 0.8 and not vivid(rgb) and distinct(rgb, out, 16):
            out.append(rgb)
    if not out and site:                                # a dark site: its ground is dark
        out.append(site[0])
    type_ink = next((c for c in site if hsv(c)[2] < 0.35 and distinct(c, out, 48)), None)
    if type_ink:                                        # type: the most used dark colour
        out.append(type_ink)
    added = 0
    for rgb in [c for c in logo if vivid(c)] + [c for c in site if vivid(c)]:
        if added >= accents:
            break
        if distinct(rgb, out, 48):                      # accents: logo first, then the site
            out.append(rgb)
            added += 1
    return ["#%02x%02x%02x" % c for c in out]


def _site_address(agent) -> str:
    """The company's own web address as people type it (no scheme, no trailing slash)."""
    try:
        site = (agent._company_website() or "").strip()
    except Exception:
        site = ""
    return re.sub(r"^https?://", "", site).strip("/").removeprefix("www.")


def _small_jpeg(image_bytes: bytes, edge: int = 1280) -> str:
    """A reference image cut down for the reader: it compares names, not pixels."""
    from io import BytesIO
    from PIL import Image
    try:
        im = Image.open(BytesIO(image_bytes)).convert("RGB")
        im.thumbnail((edge, edge))
        buf = BytesIO()
        im.save(buf, "JPEG", quality=80)
        return base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return ""


def _check(agent, path: str, texts: list[str], headline: str = "", *,
           palette: list[str] | None = None, website: str = "",
           site_refs: list[bytes] | None = None,
           trusted_texts: bool = False, logo_corner: bool = True) -> dict:
    """Read the words back off the image.

    What fails: the headline missing or wrong, ANY text garbled or misspelled, text that
    makes a claim, a wrong logo or corner, colours off the brand, a frame that looks broken.
    What does not: a supporting line the model left out - measured, the best canvas of a run
    dropped its sub-line and was retried into one with a garbled label, a worse picture
    chosen by a stricter rule - and a detail a designer would tidy where nothing is false or
    broken. Weighed the same as a false number, a stray second logo in a product mock-up
    kept a good picture off its post. Those are `flaws`: corrected when a retry is left,
    never a reason to reject the picture.

    THE READER SEES THE SITE TOO. The brief may show the company's people and characters as
    its site shows them, but the reader, shown only the picture, failed every name it read:
    the Agentra product's own coordinator, on its own homepage, was the most common reason a
    canvas was rejected. A name or label the site itself shows is the company's own."""
    from app.core.vision import describe_image
    b64 = base64.b64encode(Path(path).read_bytes()).decode()
    company = ""
    try:
        company = (agent._company_name() if hasattr(agent, "_company_name") else "") or ""
    except Exception:
        pass
    company = company or "the company"
    shown = [s for s in (_small_jpeg(b) for b in (site_refs or [])) if s]
    site_note = (f"\nThe other images are {company}'s own website, for reference only. A name or "
                 f"a label that the site itself shows is {company}'s own and is never an extra. "
                 "A sentence or a web address follows the rules below even when the site "
                 "shows it." if shown else "")
    question = _CHECK.format(texts="\n".join(f"- {t}" for t in texts),
                             company=company, site_note=site_note,
                             website=website or "the company's own address",
                             palette=", ".join(palette or []) or "the site's own colours")
    blob = None
    # Read twice before giving up: an unread image is unverified, and unverified words do
    # not ship - but one failed vision call is not evidence the words are wrong.
    for _ in range(2):
        raw = describe_image(b64, question, max_tokens=4000, references=shown)
        blob = agent._json_blob(raw) if hasattr(agent, "_json_blob") else None
        if isinstance(blob, dict):
            break
    if not isinstance(blob, dict):
        return {"pass": None, "issues": "could not read the image back"}
    # The reader's own list is checked against ours, not trusted: each intended string
    # must be found in what it saw.
    seen = _norm(" ".join(str(t) for t in (blob.get("texts_seen") or [])))
    missing = [t for t in texts if _norm(t) and _norm(t) not in seen]
    head = _norm(headline or (texts[0] if texts else ""))
    head_missing = bool(head) and head not in seen
    # A left-out line is not a garbled one: the reader lists what is WRONG, and a line
    # that is simply absent is only a note unless it is the headline.
    bad = [str(x) for x in (blob.get("misspelled_or_garbled") or [])
           if str(x).strip() and not (_norm(str(x)) in {_norm(m) for m in missing}
                                      and _norm(str(x)) != head)]
    extra = [str(x) for x in (blob.get("bad_extra_text") or []) if len(_norm(str(x))) > 2]
    if trusted_texts:
        # Set by code and checked against the founder's words before this: an intended line
        # (the old project's name, the address it moved to) is not "other" text.
        meant = {_norm(t) for t in texts}
        extra = [x for x in extra if _norm(x) not in meant
                 and not any(_norm(x) in m for m in meant)]
    issues = ([f"headline missing or wrong: {headline or texts[0]}"] if head_missing else [])
    issues += [f"misspelled: {', '.join(bad)[:200]}"] if bad else []
    notes = [m for m in missing if _norm(m) != head]
    issues += [f"garbled or claim-making text: {', '.join(extra)[:160]}"] if extra else []
    if blob.get("logo_ok") is False:
        issues.append("logo not reproduced faithfully")
    # The corner is the drawn canvas's house rule; a page designed from scratch places it.
    if logo_corner and blob.get("logo_top_right") is False:
        issues.append("logo not in the top-right corner")
    if palette and blob.get("colours_match") is False:
        issues.append(f"colours are not the brand's - background {palette[0]}, and only "
                      f"{', '.join(palette)} anywhere else")
    said = [str(i) for i in (blob.get("issues") or []) if str(i).strip()
            and (logo_corner or not re.search(r"top[\s-]?(right|left)|corner", str(i), re.I))][:3]
    finish = str(blob.get("finish") or "").strip().lower()
    if not finish and blob.get("polished") is False:    # a reader answering the older question
        finish = "unfinished"
    flaws: list[str] = []
    if finish == "unfinished":
        issues += said or ["looks unfinished"]
    elif finish == "small_flaw":
        flaws = said
    return {"pass": not issues, "issues": "; ".join(issues), "flaws": "; ".join(flaws),
            "notes": "; ".join(([f"left out: {', '.join(notes)}"] if notes else []) + flaws),
            "severity": len(issues)}


#: News gets a card. Briefed as a product screen, three transition-post pictures in a row were
#: rejected for the interface words the model invented inside them - misspelled column headers,
#: lorem ipsum, a placeholder domain - none of which the post needed.
_NEWS_CARD = ("\n\nTHIS IS AN ANNOUNCEMENT CARD. The headline, at most one supporting line, the "
              "logo, and the site's own colours and shapes - no product screen, app window, "
              "browser, dashboard or interface of any kind, and no web address: the post "
              "beside it carries the links.")


def design(agent, *, headline: str, content: str, platform: str,
           request: str = "", news: bool = False) -> dict:
    """Brief, draw and check one canvas. {} when this path cannot run, so the caller falls
    back; an error dict when it ran and produced nothing usable."""
    from app.core.config import GEMINI_API_KEY
    if not GEMINI_API_KEY:
        return {}
    logo = agent._brand_logo_path()
    if not logo:
        return {}
    from app.services.content.social_channel_strategy import canonical_platform, channel_brief
    plat = canonical_platform(platform or "linkedin")
    if news:
        # News is mostly words, and words are set, not painted. Designed from scratch first
        # (designed_page), then the set card (coded_card), and only then drawn.
        for module, fn in (("designed_page", "design_page"), ("coded_card", "design_card")):
            try:
                import importlib
                make = getattr(importlib.import_module(f"app.services.content.{module}"), fn)
                card = make(agent, headline=headline, content=content, platform=plat,
                            request=request)
            except Exception as e:
                log.warning(f"{module} failed, trying the next: {e}")
                card = {}
            if card.get("success") and card.get("qa_pass"):
                return card
    labels = site_section_labels(agent)
    brief = agent._llm_json_ctx(
        _BRIEF.format(platform=plat, content=(content or headline)[:1800],
                      headline=headline,
                      request=(f"THE FOUNDER SAID ABOUT THE PICTURE: {request}\n"
                               if request else ""),
                      sections=", ".join(labels) or "(none captured)",
                      taste=_taste(agent.company_id)) + "\n\n" + channel_brief([plat])
        + (_NEWS_CARD if news else ""),
        recall_query=f"design {headline[:60]}", max_tokens=1500,
        critique_copy=False) or {}
    texts = [str(t).strip() for t in (brief.get("texts") or []) if str(t).strip()]
    layout = str(brief.get("layout") or "").strip()
    if not texts or not layout:
        return {}
    if news:
        # Said to the drawing model too: it reaches for a product screen when the layout is quiet.
        layout += _NEWS_CARD

    refs, section_note = _site_references(agent, str(brief.get("section") or ""))
    if not refs:
        return {}
    refs.append(Path(logo).read_bytes())
    company = ""
    try:
        company = (agent._company_name() if hasattr(agent, "_company_name") else "") or ""
    except Exception:
        pass
    company = company or "the company"

    svc = agent._assets
    palette = _palette(refs[0], refs[-1]) if refs else []
    website = _site_address(agent)
    # The company's address is the only one that may appear, exactly: a post that mentioned a
    # form "in our bio" came back with a made-up agentra.live/epost-form in the frame, and
    # with "its own subdomains" allowed, the next drew a dashboard.agentra.live that does not
    # exist. Which subdomains are real is not something the model or the reader can know.
    # NO ADDRESS BAR AT ALL. Told the bar must read exactly the address, the model still filled
    # it from the post - a transition post drew app.<domain> and the old project's domain, and
    # the correction pass kept one, so both tries were rejected over a strip nobody reads.
    website_rule = (f"\nDraw no browser address bar: a product screen is the app window itself. "
                    f"Any web address shown reads exactly {website}: no other address, "
                    "subdomain, page path, link or form address."
                    if website else "")
    palette_text = ", ".join(palette) or "the site's own colours"
    texts_text = "\n".join(f'- "{t}"' for t in texts)
    best: tuple | None = None       # (rank, asset_id, out, qa) - the best so far
    for attempt in range(_ATTEMPTS):
        # The second pass corrects the best picture so far when the reader could say what is
        # wrong with it; only an image nobody could read is drawn again from the brief.
        base = best if best is not None and best[3].get("pass") is not None else None
        if base is None:
            prompt = _DRAW.format(platform=plat, company=company, layout=layout,
                                  section_note=section_note, palette=palette_text,
                                  website_rule=website_rule, texts=texts_text)
            references = refs
        else:
            prev = base[3]
            problems = [p for p in (str(prev.get("issues") or "").split("; ")
                                    + str(prev.get("flaws") or "").split("; ")) if p.strip()]
            prompt = _FIX.format(platform=plat, company=company, texts=texts_text,
                                 problems="\n".join(f"- {p}" for p in problems),
                                 palette=palette_text, website_rule=website_rule)
            references = [Path(base[2]).read_bytes()] + refs
        data = svc._call_gemini_image(
            prompt, _aspect_for(plat), reference_bytes=references, image_size="2K",
            models=_FIRST_MODELS if attempt == 0 else _ESCALATE_MODELS)
        if not data:
            return {"success": False,
                    "error": getattr(svc, "_last_image_error", "") or "no image returned"}
        asset_id = str(uuid.uuid4())
        from app.services.content.asset_generation_service import _STORAGE_ROOT
        out = _STORAGE_ROOT / agent.company_id / f"{asset_id}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        _fit_canvas(str(out), plat)
        qa = _check(agent, str(out), texts, str(brief.get("headline") or ""),
                    palette=palette, website=website, site_refs=refs[:-1])
        log.info(f"canvas attempt {attempt + 1}: pass={qa.get('pass')} {qa.get('issues')} "
                 f"{qa.get('notes') or ''}")
        # KEEP THE BETTER ONE, NOT THE LATER ONE. A retry is not an improvement by being
        # second; it is compared - what blocks it first, then what a designer would tidy -
        # and the first stays when the second is no better.
        flaws = [f for f in str(qa.get("flaws") or "").split("; ") if f.strip()]
        rank = (99, 99) if qa.get("pass") is None else (int(qa.get("severity") or 0), len(flaws))
        if best is None or rank < best[0]:
            best = (rank, asset_id, out, qa)
        if qa.get("pass") is True and not flaws:
            break
    _, asset_id, out, qa = best

    svc._save_to_db(
        asset_id=asset_id, company_id=agent.company_id, asset_type="image",
        prompt=str(brief.get("headline") or headline)[:500],
        full_prompt=f"designed canvas / {brief.get('idea') or ''}"[:1000],
        platform=plat, style="designed-canvas", dimensions="",
        file_path=str(out), agent_role=getattr(agent, "ROLE", ""),
        department_id=getattr(agent, "_dept_id", None),
        tags=["branded", "designed-canvas"])
    return {"success": True, "asset_id": asset_id, "file_path": str(out),
            "headline": brief.get("headline") or headline, "idea": brief.get("idea") or "",
            "texts": texts, "qa_pass": qa.get("pass") is True,
            "qa_issues": qa.get("issues") or "", "qa_notes": qa.get("notes") or "",
            "art_direction": "designed-canvas"}
