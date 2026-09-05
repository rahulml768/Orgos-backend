"""Creative Director: one call, a visual brief, nothing rendered yet.

This is the foundation of Jordan's pipeline. A renderer without a brief is picking a
layout from taste - which is how five directions ended up feeling like one poster.
The Director reads the content and returns the four things everything downstream
needs, in this exact shape:

    {visual_idea, asset_need, direction, composition_params}

`asset_need` is a description of WHAT the frame needs, not WHERE it comes from.
Where is the asset resolver's job, and that order is written in code, not here.
"""
from __future__ import annotations

import re
from typing import Callable

from app.core.logger import get_logger
from app.services.content.art_directions import (
    DIRECTIONS,
    DIRECTIONS_WITH_PICTURE,
)

log = get_logger(__name__)

#: What the resolver is allowed to hunt for. `none` means the direction IS the visual
#: (a spotlight number, an editorial statement) and no picture should be fetched.
ASSET_KINDS = ("existing", "site_section", "css_visual", "ai", "none")

#: Spotlight and photo are the two directions that actually get used. Editorial / quote /
#: grid stay unparameterized until they earn the same traffic.
PARAM_DIRECTIONS = ("spotlight", "photo")

SPOTLIGHT_DEFAULTS: dict = {
    "figure_scale": "auto",   # auto | hero | large | compact
    "figure_align": "left",   # left | center
    "copy_place": "beside",   # beside | below
    "show_nodes": "auto",     # auto | yes | no
}

PHOTO_DEFAULTS: dict = {
    "text_anchor": "auto",    # auto | bottom-left | bottom-right | left | right
    "overlay": "scrim",       # scrim | band | none
    "crop": "cover",          # cover | contain
}

_NUMBER_RE = re.compile(
    r"(?:^|\s)(\d{1,4}(?:[.,]\d+)?)\s*(%|x|×|agents?|people|teams?|"
    r"faster|more|less|hours?|days?|weeks?|months?)?\b",
    re.I,
)
_QUOTE_RE = re.compile(r'[“"][^”"]{12,}[”"]')

#: A dot row is a tally: one dot per thing. Only a unit you can count things in earns
#: one. "40% faster" is not forty percents, so it gets no dots - it used to get twelve.
COUNTABLE_UNITS = ("agent", "agents", "people", "team", "teams")


#: What the FOUNDER's own words demanded about the picture, as opposed to what the
#: Director inferred from the copy. Empty means they said nothing and the Director
#: decides alone. This is a separate field precisely so the two cannot be confused: a
#: request is an instruction, and an inference is a guess.
FOUNDER_ASKED = ("", "picture", "no_picture", "generated_picture")


def empty_asset_need(*, kind: str = "none", query: str = "") -> dict:
    return {
        "kind": kind if kind in ASSET_KINDS else "none",
        "query": (query or "").strip(),
        "url": "",
        "section_hint": "",
        "css_style": "",
        "ai_prompt": "",
        "founder_asked": "",
        # PEOPLE ARE THE FOUNDER'S CALL, NOT AN INSTINCT. Asked for a picture of
        # "seven agents" the Director twice reached for humanoid figures - once
        # seven translucent bodies in a row, once a glass man at a lectern with a
        # malformed hand - because an abstract noun invites a literal drawing of
        # it. Said in a prompt not to, it did it anyway, twice. So it answers here
        # and the code acts on the answer.
        "people": False,
    }


def default_composition_params(direction: str) -> dict:
    if direction == "spotlight":
        return dict(SPOTLIGHT_DEFAULTS)
    if direction == "photo":
        return dict(PHOTO_DEFAULTS)
    return {}


def normalize_brief(raw: dict | None, *, content: str = "") -> dict:
    """Coerce anything the model (or a heuristic) returned into the contract shape.

    A missing key, a made-up direction, composition params on editorial - all of those
    silently produce a cosmetic renderer. This is the one place the shape is enforced.
    """
    data = raw if isinstance(raw, dict) else {}
    direction = str(data.get("direction") or "").strip().lower()
    if direction not in DIRECTIONS:
        direction = heuristic_direction(content or str(data.get("visual_idea") or ""))

    idea = str(data.get("visual_idea") or "").strip()
    if not idea:
        idea = (content or "").strip().split("\n")[0][:220] or "brand statement on a designed ground"

    need_raw = data.get("asset_need")
    if not isinstance(need_raw, dict):
        need_raw = {}
    kind = str(need_raw.get("kind") or "").strip().lower()
    if kind not in ASSET_KINDS:
        kind = "css_visual" if direction not in ("photo", "product") else "site_section"
        if direction in ("editorial", "spotlight", "quote", "grid") and not (
                need_raw.get("query") or need_raw.get("url")):
            kind = "none"
    need = empty_asset_need(kind=kind, query=str(need_raw.get("query") or ""))
    need["url"] = str(need_raw.get("url") or "").strip()
    need["section_hint"] = str(need_raw.get("section_hint") or "").strip()
    css = str(need_raw.get("css_style") or "").strip().lower()
    need["css_style"] = css if css in ("gradient", "glow", "wash", "grid", "solid") else ""
    need["ai_prompt"] = str(need_raw.get("ai_prompt") or "").strip()
    need["people"] = bool(need_raw.get("people"))
    asked = str(need_raw.get("founder_asked") or "").strip().lower()
    need["founder_asked"] = asked if asked in FOUNDER_ASKED else ""

    # THE FOUNDER OUTRANKS THE INFERENCE. Asked in plain words for "a real picture behind
    # the words, not a flat colour", the piece still came back as type on a cream ground:
    # the request never reached the Director, which read only the headline, sensibly chose
    # `editorial`, and `editorial` cannot hold a picture. Two correct decisions ate one
    # explicit instruction. So the instruction is carried in its own field and settled
    # here, in code, rather than left to a sentence in a prompt.
    if need["founder_asked"] in ("picture", "generated_picture"):
        if direction not in DIRECTIONS_WITH_PICTURE:
            # `photo` is the one that puts a picture BEHIND the words; `product` frames a
            # screenshot beside them and needs a real UI to exist.
            direction = "photo"
        if need["kind"] == "none":
            need["kind"] = "ai" if need["founder_asked"] == "generated_picture" else "existing"
    elif need["founder_asked"] == "no_picture":
        keep = need["founder_asked"]
        need = empty_asset_need(kind="none")
        need["founder_asked"] = keep

    # A picture is only ever placed by `photo` and `product`. Asked for a spotlight, the
    # model still returned kind="site_section", and the resolver dutifully drove a browser
    # to a live page for a frame that never reads the file. The direction decides whether
    # a picture is wanted at all; the model only gets to say which kind.
    if direction not in DIRECTIONS_WITH_PICTURE:
        keep = need["founder_asked"]
        need = empty_asset_need(kind="none")
        need["founder_asked"] = keep

    params_raw = data.get("composition_params")
    params = default_composition_params(direction)
    if direction in PARAM_DIRECTIONS and isinstance(params_raw, dict):
        for key in list(params.keys()):
            val = params_raw.get(key)
            if val is not None and str(val).strip():
                params[key] = str(val).strip().lower()
        params = _clamp_params(direction, params)

    return {
        "visual_idea": idea[:400],
        "asset_need": need,
        "direction": direction,
        "composition_params": params,
    }


def _clamp_params(direction: str, params: dict) -> dict:
    if direction == "spotlight":
        if params.get("figure_scale") not in ("auto", "hero", "large", "compact"):
            params["figure_scale"] = "auto"
        if params.get("figure_align") not in ("left", "center"):
            params["figure_align"] = "left"
        if params.get("copy_place") not in ("beside", "below"):
            params["copy_place"] = "beside"
        if params.get("show_nodes") not in ("auto", "yes", "no"):
            params["show_nodes"] = "auto"
    elif direction == "photo":
        if params.get("text_anchor") not in (
                "auto", "bottom-left", "bottom-right", "left", "right"):
            params["text_anchor"] = "auto"
        if params.get("overlay") not in ("scrim", "band", "none"):
            params["overlay"] = "scrim"
        if params.get("crop") not in ("cover", "contain"):
            params["crop"] = "cover"
    return params


def heuristic_direction(content: str) -> str:
    """A direction from the content itself when no model is available.

    Same rules the design_creative tool already tells Jordan: a number is a spotlight,
    a screenshot is a product, a quoted sentence is a quote, a list is a grid.
    """
    text = (content or "").strip()
    low = text.lower()
    if any(w in low for w in ("screenshot", "dashboard", "ui ", "product shot", "the app")):
        return "product"
    if any(w in low for w in ("photo of", "photograph", "portrait", "on location")):
        return "photo"
    lines = [ln.strip(" -•\t") for ln in text.splitlines() if ln.strip()]
    if len(lines) >= 4 and all(len(ln) < 80 for ln in lines[1:5]):
        return "grid"
    if _QUOTE_RE.search(text) or low.startswith(("they said", "she said", "he said", "quote")):
        return "quote"
    if _NUMBER_RE.search(text):
        return "spotlight"
    return "editorial"


def heuristic_direct(content: str, *, site_url: str = "") -> dict:
    """The brief with no LLM. Always valid. Used as fallback and in tests."""
    direction = heuristic_direction(content)
    idea = (content or "").strip().split("\n")[0][:220] or "brand statement"
    if direction == "spotlight":
        need = empty_asset_need(kind="none")
        params = dict(SPOTLIGHT_DEFAULTS)
        m = _NUMBER_RE.search(content or "")
        if m and len(re.sub(r"[^0-9]", "", m.group(1))) <= 2:
            params["figure_scale"] = "hero"
            unit = (m.group(2) or "").strip().lower()
            params["show_nodes"] = "yes" if unit in COUNTABLE_UNITS else "no"
        idea = f"A single figure owns the frame: {idea}"
    elif direction == "photo":
        need = empty_asset_need(kind="existing" if not site_url else "site_section",
                                query=idea)
        need["url"] = site_url
        params = dict(PHOTO_DEFAULTS)
        idea = f"A photograph carries the frame; type sits in the quiet region. {idea}"
    elif direction == "product":
        need = empty_asset_need(kind="site_section", query="product UI")
        need["url"] = site_url
        params = {}
        idea = f"The real product UI, not a mock. {idea}"
    else:
        need = empty_asset_need(kind="none")
        params = {}
        idea = f"Type-led {direction} composition. {idea}"
    return {
        "visual_idea": idea[:400],
        "asset_need": need,
        "direction": direction,
        "composition_params": params,
    }


_DIRECTOR_PROMPT = """You are the Creative Director for a brand's in-house designer.
Read the content and return ONE visual brief. Do not write copy. Do not pick an asset
source - that is resolved in code later. You only say WHAT the picture needs.

Pick `direction` from what the post IS, not from taste:
  editorial - a statement or announcement. Light ground, black type.
  spotlight - one number is the point (7 agents, 40% faster).
  product   - there is a real screenshot/UI to show.
  quote     - one memorable sentence.
  grid      - a SET: roster, features, line-up.
  photo     - a photograph carries the whole frame.

composition_params ONLY for spotlight and photo. Empty object for the others.
spotlight: figure_scale (auto|hero|large|compact), figure_align (left|center),
           copy_place (beside|below), show_nodes (auto|yes|no)
photo:     text_anchor (auto|bottom-left|bottom-right|left|right),
           overlay (scrim|band|none), crop (cover|contain)

THE FOUNDER'S REQUEST, when there is one, outranks anything you infer from the content.
Read it for what it says about the PICTURE and answer asset_need.founder_asked:
  ""                  - they said nothing about a picture; decide for yourself
  "picture"           - they want a picture behind the words
  "generated_picture" - they want one MADE, not fetched
  "no_picture"        - they want type on a designed ground, no picture
Answer for what they asked, not for what would look good. Where they said nothing, leave
it empty - an empty answer is the honest one, and the direction then decides alone.

ASKING FOR A GRAPHIC IS NOT ASKING FOR A PICTURE. Every request that reaches you is a
request for an image; that a founder said "make an image", "branded image for the post",
"a graphic", "a creative" or "a visual" tells you nothing about what should be IN it.
Read "branded image for the LinkedIn post" as picture and every post in a set comes back
the same way - the same photograph, the same layout, three copies of one poster. This
field is only for something said about the PICTURE ITSELF: a photo behind the words, a
real photograph, a shot of the product, no picture at all, one MADE rather than fetched.
Nothing said about the picture means empty, however plainly they asked for the graphic.

asset_need.kind is a HINT of what the frame needs, never where to get it:
  none         - type is the visual, no picture
  existing     - something like this may already be in the library
  site_section - a real page/section of the product
  css_visual   - a designed CSS ground is enough (gradient/glow/wash/grid/solid)
  ai           - a made picture
Never ask for a stock photo.

A SCREENSHOT IS EVIDENCE, NOT DECORATION. site_section earns its place when the point is
that the thing WORKS - a dashboard, a flow, a number on a real page a reader can go and
check. An announcement, a claim, a statement of what the company believes is not evidence
of anything, and a screenshot behind it is the same picture every time. Where there is
nothing to show, the direction is the visual (none) or the picture is made (ai).

WRITE ai_prompt LIKE A PHOTOGRAPHER'S BRIEF, NOT A DESCRIPTION OF A DIAGRAM. This is the
single thing that decides whether the picture looks bought or generated, and the generator
is far better than the prompts it usually gets. "A modern illustration of seven abstract
agent figures on a luminous registry background, using the brand palette" is what a weak
brief looks like: it names a concept, asks for an "illustration", and leaves everything a
camera would decide unsaid. Name four things instead, every time:

  MATERIAL - what the thing is made of. Glass, polished resin, brushed metal, liquid,
             smoke, silk. Translucent or opaque, glossy or matte.
  LIGHT    - where it comes from and what it does. A single studio key, rim light from
             behind, volumetric glow, soft falloff into near-black.
  LENS     - how it is seen. Macro, shallow depth of field, cinematic, ultra clean,
             high polish, subtle grain.
  SPACE    - the composition, including where NOT to put anything, because type is
             placed over this afterwards and needs somewhere quiet to sit.
  GROUND   - what the subject sits against, named in the brand's own colours. Left
             unsaid, the generator reaches for studio grey and the brand survives only
             inside the object: a violet company came back as a purple ball on a grey
             floor. Say the ground, and say it in hex. One clean field, nothing floating
             in it - stray bokeh and lens flares are the generator filling a gap you
             left, and they read as machine-made.

One subject, not a collection. Seven of something is a diagram; one form that carries the
idea is a picture. Do not use the words "illustration", "graphic", "design" or "infographic"
- they pull the generator toward flat vector art. Say what a camera would see.

NEVER DRAW AN ABSTRACT NOUN AS A PERSON. "Seven agents" is not seven people, "the network"
is not a crowd, "the team" is not four figures at a desk. Asked for seven agents, this
produced seven faceless translucent humanoids standing in a row - which is the single
fastest way to be clocked as machine-made, and it says nothing a reader did not already
know from the headline. A picture earns its place by showing something the words cannot.

ANSWER `people` HONESTLY - it is the one that decides. true ONLY when the founder's
own request describes a scene with people in it. Not when the copy mentions agents,
users, teams, developers or customers; not when a figure would "bring it to life".
If you are answering true because the subject felt like it wanted a person, the
answer is false.

People belong in the frame when the FOUNDER asked for a scene with people in it - a launch
night, a room, a moment they described. That is a real instruction and it is theirs to
give. Reaching for figures on your own to illustrate a concept is not the same thing, and
it is the one to avoid. When a scene is called for, describe it with the same five things.

The one hard rule is that the picture carries NO WRITING of any kind: the headline is
composited over it afterwards and generated letters collide with real type.

Return JSON only:
{
  "visual_idea": "one or two sentences, what the eye should hit first",
  "asset_need": {
    "kind": "none|existing|site_section|css_visual|ai",
    "query": "short search/capture phrase",
    "url": "",
    "section_hint": "",
    "css_style": "gradient|glow|wash|grid|solid|",
    "ai_prompt": "the picture to make, empty unless kind is ai",
    "founder_asked": "|picture|generated_picture|no_picture",
    "people": false
  },
  "direction": "editorial|spotlight|product|quote|grid|photo",
  "composition_params": {}
}
"""


def direct(
    content: str,
    *,
    brand_voice: list[str] | None = None,
    palette: list[str] | None = None,
    site_url: str = "",
    platform: str = "",
    request: str = "",
    llm_json: Callable[..., dict] | None = None,
) -> dict:
    """One call. Content in, a valid brief out. Never raises; never returns empty keys."""
    content = (content or "").strip()
    request = (request or "").strip()
    fallback = heuristic_direct(content, site_url=site_url)
    if not content:
        return fallback
    if llm_json is None:
        return fallback

    # The founder's words go FIRST and labelled as theirs. Handed only the headline,
    # the Director had no way to know a picture had been asked for at all.
    evidence_parts = []
    if request:
        evidence_parts.append(f"THE FOUNDER ASKED FOR:\n{request[:1200]}")
    evidence_parts.append(f"CONTENT:\n{content[:3000]}")
    if platform:
        evidence_parts.append(f"PLATFORM: {platform}")
    if site_url:
        evidence_parts.append(f"COMPANY SITE: {site_url}")
    if palette:
        # THE LEADING FEW, NOT THE WHOLE CAPTURE. A stylesheet yields the brand's colours
        # and also its success-greens and link-blues; handed all six, the Director wrote
        # them all into the image prompt and a violet brand came back with green and blue
        # in it. The capture is ordered by how much the site actually uses each one, so
        # the front of the list is the brand and the tail is state colour.
        evidence_parts.append("PALETTE (use these and no others): "
                              + ", ".join(str(c) for c in palette[:3]))
    if brand_voice:
        evidence_parts.append("THEIR WORDS:\n" + "\n".join(f"- {v}" for v in brand_voice[:8]))
    try:
        raw = llm_json(_DIRECTOR_PROMPT, "\n\n".join(evidence_parts), max_tokens=800)
    except Exception as e:
        log.warning(f"creative director llm failed: {e}")
        return fallback
    if not isinstance(raw, dict) or not raw:
        return fallback
    brief = normalize_brief(raw, content=content)
    brief["asset_need"]["people"] = _people_confirmed(
        brief["asset_need"].get("people"), request, llm_json)
    if site_url and not brief["asset_need"]["url"] and brief["asset_need"]["kind"] == "site_section":
        brief["asset_need"]["url"] = site_url
    return brief


def _people_confirmed(claimed, request: str, llm_json) -> bool:
    """Check a `people: true` against the founder's request alone.

    One field among eight in a large JSON is the least reliable part of the answer, and
    this is the field that decides whether a chrome humanoid appears in the frame.
    Measured: identical content and request returned false three times and then true, and
    the true run produced a figure nobody had asked for.

    So the claim is re-asked as the only question in its own call, against the founder's
    words and nothing else. A narrow question is answered far more consistently than a
    wide one - the same lesson as rewriting one post per call instead of a whole batch.

    Fails closed. No request means nobody asked; an unreadable answer is not a yes.
    """
    if not claimed:
        return False
    text = (request or "").strip()
    if not text:
        return False
    try:
        out = llm_json(
            "Answer one question about a request for an image.\n"
            "Did the person ASK for people to appear in the picture - a crowd, a face, a "
            "figure, someone doing something? Describing a product, a concept, a mood or "
            "a material is not asking for people. Neither is a noun that merely NAMES "
            "people - agents, users, teams, developers, customers - when nothing says to "
            "show one. But asking to SHOW one is asking: 'a developer at a laptop', 'a "
            "founder on stage', 'a crowd' all count, however briefly they are put.\n"
            'Return ONLY: {"people": true} or {"people": false}',
            text[:1200], max_tokens=40)
        return bool(isinstance(out, dict) and out.get("people") is True)
    except Exception as e:
        log.warning(f"people check unavailable, assuming no: {e}")
        return False
