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
5. Any page, browser or screen in the frame is this company's own product. Never another
   company's name, logo or web address, and never a placeholder like "yourcompany.com".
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
faithfully and small, with the name beside it.

LAYOUT: {layout}

WORDS - render these exactly, spelled exactly, crisp and legible:
{texts}
Any other word in the frame - a label inside the product interface - must be short, real
English, spelled correctly and say nothing factual (no numbers, names or results). No badge,
button or tag with words beyond these. Any page or browser shown is {company}'s own: no other
company's name, logo or web address, and no placeholder brand or domain.

Composition: generous whitespace, a clear hierarchy, the headline largest. Keep every word
and the logo well inside the frame, clear of the top and bottom edges. Premium and calm,
like a launch graphic from a top software company. No stock photography, no robots or
humanoids, no glowing effects, no invented charts or numbers, no watermark."""

_CHECK = """Design QA for a finished social graphic. First read EVERY piece of text visible
in the image, exactly as rendered. Then judge.

The graphic was meant to contain exactly these strings:
{texts}

Return JSON only: {{"texts_seen": ["each text exactly as rendered"],
 "misspelled_or_garbled": ["any intended string that is wrong, cut off or garbled"],
 "bad_extra_text": ["any OTHER text that is garbled, nonsense, misspelled, cut off, or
   states a number, a name or a result - and any company name, logo or web address that is
   not {company}'s own, placeholders like yourcompany.com included. Short correct interface
   labels are fine - do not list those. Ignore {company}'s name beside its logo."],
 "logo_ok": true|false, "polished": true|false,
 "issues": ["short, concrete"]}}"""


def _fit_canvas(path: str, platform: str) -> None:
    """Bring a designed canvas to the platform's shape WITHOUT cutting its content.

    The model draws 16:9 and LinkedIn is 1.91:1, and the usual centre-crop took the top and
    bottom 3.5% - which is where a designed frame puts its logo and its button: one came
    back with the Approve button sliced in half. A designed canvas sits on a flat ground,
    so the missing width is added as more of that ground instead. Only a frame whose edges
    are not flat (a photograph to the border) is cropped, as before.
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
    edge = [im.getpixel((x, y)) for x in (0, w - 1) for y in range(0, h, max(1, h // 40))]
    spread = max(max(c[i] for c in edge) - min(c[i] for c in edge) for i in range(3))
    if spread <= 24:
        ground = tuple(sorted(c[i] for c in edge)[len(edge) // 2] for i in range(3))
        if w / h < want:
            canvas = Image.new("RGB", (round(h * want), h), ground)
            canvas.paste(im, ((canvas.width - w) // 2, 0))
        else:
            canvas = Image.new("RGB", (w, round(w / want)), ground)
            canvas.paste(im, (0, (canvas.height - h) // 2))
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


def site_section_labels(agent) -> list[str]:
    from app.services.content.asset_generation_service import _STORAGE_ROOT
    f = _STORAGE_ROOT / agent.company_id / "brand" / "site_sections.txt"
    if not f.exists():
        _site_references(agent, "")
    if not f.exists():
        return []
    return [ln.partition("\t")[0] for ln in f.read_text(encoding="utf-8").splitlines()
            if ln.strip()][:12]


def _check(agent, path: str, texts: list[str], headline: str = "") -> dict:
    """Read the words back off the image.

    What fails: the headline missing or wrong, ANY text garbled or misspelled, text that
    makes a claim, a wrong logo, an unpolished frame. What does not: a supporting line the
    model left out - measured, the best canvas of a run dropped its sub-line and was
    retried into one with a garbled label, a worse picture chosen by a stricter rule."""
    from app.core.vision import describe_image
    b64 = base64.b64encode(Path(path).read_bytes()).decode()
    company = ""
    try:
        company = (agent._company_name() if hasattr(agent, "_company_name") else "") or ""
    except Exception:
        pass
    question = _CHECK.format(texts="\n".join(f"- {t}" for t in texts),
                             company=company or "the company")
    blob = None
    # Read twice before giving up: an unread image is unverified, and unverified words do
    # not ship - but one failed vision call is not evidence the words are wrong.
    for _ in range(2):
        raw = describe_image(b64, question, max_tokens=4000)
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
    issues = ([f"headline missing or wrong: {headline or texts[0]}"] if head_missing else [])
    issues += [f"misspelled: {', '.join(bad)[:200]}"] if bad else []
    notes = [m for m in missing if _norm(m) != head]
    issues += [f"garbled or claim-making text: {', '.join(extra)[:160]}"] if extra else []
    if blob.get("logo_ok") is False:
        issues.append("logo not reproduced faithfully")
    if blob.get("polished") is False:
        issues += [str(i) for i in (blob.get("issues") or [])][:2] or ["not polished"]
    return {"pass": not issues, "issues": "; ".join(issues),
            "notes": (f"left out: {', '.join(notes)}" if notes else ""), "severity": len(issues)}


def design(agent, *, headline: str, content: str, platform: str,
           request: str = "") -> dict:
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
    labels = site_section_labels(agent)
    brief = agent._llm_json_ctx(
        _BRIEF.format(platform=plat, content=(content or headline)[:1800],
                      headline=headline,
                      request=(f"THE FOUNDER SAID ABOUT THE PICTURE: {request}\n"
                               if request else ""),
                      sections=", ".join(labels) or "(none captured)",
                      taste=_taste(agent.company_id)) + "\n\n" + channel_brief([plat]),
        recall_query=f"design {headline[:60]}", max_tokens=1500,
        critique_copy=False) or {}
    texts = [str(t).strip() for t in (brief.get("texts") or []) if str(t).strip()]
    layout = str(brief.get("layout") or "").strip()
    if not texts or not layout:
        return {}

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
    issues = ""
    best: tuple | None = None       # (severity, asset_id, out, qa) - the better of the two
    for attempt in range(2):
        prompt = _DRAW.format(platform=plat, company=company, layout=layout,
                              section_note=section_note,
                              texts="\n".join(f'- "{t}"' for t in texts))
        if issues:
            prompt += (f"\n\nA FIRST VERSION FAILED REVIEW: {issues}. Fix exactly that; keep "
                       "everything else.")
        data = svc._call_gemini_image(
            prompt, _aspect_for(plat), reference_bytes=refs, image_size="2K",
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
        qa = _check(agent, str(out), texts, str(brief.get("headline") or ""))
        log.info(f"canvas attempt {attempt + 1}: pass={qa.get('pass')} {qa.get('issues')} "
                 f"{qa.get('notes') or ''}")
        # KEEP THE BETTER ONE, NOT THE LATER ONE. A retry is not an improvement by being
        # second; it is compared, and the first stays when the second is no better.
        sev = 99 if qa.get("pass") is None else int(qa.get("severity") or 0)
        if best is None or sev < best[0]:
            best = (sev, asset_id, out, qa)
        if qa.get("pass") is True:
            break
        issues = qa.get("issues") or ""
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
