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
    DIRECTIONS_PICTURE_LED,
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
        # THE WORDS THE CLAIM RESTS ON. `founder_asked` decides the layout in code, and
        # asked as a bare judgement it came back "picture" for an internal sub-task eight
        # times out of eight. A claim that has to cite itself is a different question:
        # there is nothing to quote in "make a branded image for the LinkedIn post".
        "founder_words": "",
        # SEVERAL THINGS, OR ONE THING SEVERAL TIMES. Identical copies read as
        # infrastructure - one unit, repeated - and a registry, a marketplace or a roster
        # is the opposite: distinct things held in one system. Seven identical modules
        # came back for "agents on the registry" and read as servers. Only the Director
        # knows which the picture means, because it wrote the idea.
        "distinct_set": False,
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


def _quote_is_theirs(quote: str, request: str) -> bool:
    """Did the founder actually write these words?

    Not a judgement about what they meant - only whether the quoted words are in the text
    they sent. A claim about the founder's instruction that cannot point at the
    instruction is an inference wearing its clothes, and inference already has its own
    channel: the direction.

    Whitespace is normalised because a model re-wraps what it quotes; nothing else is,
    because a "quote" that has been reworded is not one.
    """
    words = " ".join((quote or "").split()).lower()
    said = " ".join((request or "").split()).lower()
    if not words or not said:
        return False
    # Quoting the whole request is not gaming it - a founder whose entire message is
    # "shoot it like a packed launch night, confetti, a violet skyline" has no shorter
    # honest quote, and requiring one threw away four true claims out of four. Whether
    # the quoted words are ABOUT the picture is a judgement, and judgement is asked for
    # separately in _picture_request_confirmed.
    return words in said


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
    # Recorded, not judged. Whether the quote is really the founder's is checked in
    # `direct()`, where the request is - see _founder_claim_survives. This function shapes
    # what it was handed and nothing else, so a caller with no request still gets a brief
    # that means what it says.
    need["founder_words"] = str(need_raw.get("founder_words") or "").strip()[:300]
    need["distinct_set"] = bool(need_raw.get("distinct_set"))

    # THE FOUNDER OUTRANKS THE INFERENCE. Asked in plain words for "a real picture behind
    # the words, not a flat colour", the piece still came back as type on a cream ground:
    # the request never reached the Director, which read only the headline, sensibly chose
    # `editorial`, and `editorial` cannot hold a picture. Two correct decisions ate one
    # explicit instruction. So the instruction is carried in its own field and settled
    # here, in code, rather than left to a sentence in a prompt.
    if need["founder_asked"] in ("picture", "generated_picture"):
        # PICTURE-LED, not merely picture-capable. `editorial` can hold a picture now, and
        # keying this on the wider tuple would leave a founder who asked for a photograph
        # looking at a side panel - which is the failure the rule was written against.
        if direction not in DIRECTIONS_PICTURE_LED:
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


#: WHAT MAY NEVER BE IN A FRAME, in one place because more than one prompt needs it.
#: The Director's brief is built from this, and so is the step that derives a company's
#: visual vocabulary - which, written its own shorter list, asked in a single call for a
#: hand on a button, a web of nodes joined by lines, an avatar, a page of glowing ledger
#: entries and a flowchart. Every one of those is forbidden here and was forbidden there
#: too, in a copy that had drifted. A rule with two copies has one that is wrong.
FRAME_RULES = """\
A PICTURE, NOT A CHART - which is a different rule from "only one thing". A photograph may
hold several elements in a relationship: forms arranged around a centre, one shape feeding
another, something near and something far. That is composition, and it is how a picture
carries an idea the headline cannot.

What reads as machine-made is the DIAGRAM, and a diagram is a specific thing: labelled
boxes, arrows drawn between concepts, a node-and-edge graph, a grid of identical icons,
anything whose lines exist to mean something rather than to be there. Never those.

This is NOT a ban on things being connected or ordered. A camera cannot photograph an arrow
between two ideas, and it photographs a cable, a rail, a slot, a row, one part seated in
another every day of the week. Physical connection is a photograph; conceptual connection
is a slide. "A rack of identical modules with one slot empty" is a scene. "Seven agent icons
connected to a hub" is a slide.

Do not use the words "illustration", "graphic", "design" or "infographic" - they pull the
generator toward flat vector art. Say what a camera would see.

NEVER DRAW AN ABSTRACT NOUN AS A PERSON. "Seven agents" is not seven people, "the network"
is not a crowd, "the team" is not four figures at a desk. Asked for seven agents, this
produced seven faceless translucent humanoids standing in a row - which is the single
fastest way to be clocked as machine-made, and it says nothing a reader did not already
know from the headline. A picture earns its place by showing something the words cannot.

NOTHING IN THE FRAME MAY READ. Asked for "a glowing 'Pay per call' badge", the generator
drew a badge reading "ac64f" and a post went out with a nonsense word glowing in the middle
of it. No image generator can spell; every one will happily draw the SHAPE of type and fill
it with noise. So: no words, no numerals, no logos, no icons, no glyphs, no screen showing
a UI, no label, no sign, no nameplate.

BUT THAT IS A BAN ON TEXT, NOT ON ENGINEERING, and read as the second it empties the frame.
A panel, a module, a rack, a port, a connector, a rail, a bracket, a housing, a machined
slot, a lens, a cable - these are made things with structure and no text anywhere on them,
and they are most of what an industrial photograph is FOR. Banned along with the lettering,
what is left is a smooth abstract blob on a floor, which is what came back: forms so
featureless that a reader could not tell what the company does or that anyone built
anything. Reach for structure. Keep it wordless.

Say the thing without its label. A price becomes a weight, a status becomes a light, a
product becomes the material and the machining it is made of. If the idea cannot survive
losing its words it was the headline's idea, not the picture's - and the headline is
composited over this afterwards, in real type, where it will be legible.

"""


#: WHAT A PICTURE HAS TO DO, in the founder's own words, and the companion to FRAME_RULES:
#: that constant says what may never be in a shot, this says what must. Read by the brief
#: and by the step that derives a company's visual vocabulary, so the two cannot drift
#: apart about what a good pairing is.
METAPHOR_RULE = """\
EVERY PICTURE CARRIES ITS IDEA THROUGH AT LEAST ONE PHYSICAL METAPHOR - a thing that exists,
that a hand could touch and a camera could focus on, standing for the idea the words are
about.

The test is which way the explaining runs. If the picture only makes sense once you have
read the headline, the headline is explaining the picture, and the picture is decoration. It
should work the other way: the two say the same thing in different languages, and each is
better for the other being there.

This is how the move is made - on a company whose ideas happen to be these. Yours will have
different ideas and they get different objects; what carries across is that each one becomes
a thing rather than a mood:

  a registry            an organised set of modules and slots
  a workflow            stations in sequence, one after another
  parts working together  distinct physical units meeting, seated, engaged
  security              an enclosure, a barrier, access that is controlled
  memory                layered structure that persists
  scaling               the same unit repeated
  integration           connectors that fit, joining two systems
  a marketplace         an organised collection of distinct assets

Never the mood of the idea - not "a sense of trust", not "the feeling of speed". A mood is
the same picture for every company; an object belongs to one.

REPEAT THE CONTAINER, VARY WHAT IS IN IT. When several forms stand for several distinct
things - agents, listings, members of a set - identical copies say the wrong word. A rack of
identical modules reads as SERVERS: one thing, many times. The same rack with a different
form in each bay - one ribbed, one smooth, one faceted, one round - reads as distinct things
held in one system, which is what a registry, a marketplace or a roster actually is. Keep
the housing regular and let the occupants differ.

NO FLOATING BLOBS. A smooth featureless shape hovering over a floor is what comes back when
every specific thing has been ruled out, and it says nothing about any company: no structure,
no scale, nothing made. If the frame has no edges, no seating, no joint and no machining in
it, the idea has not been given a body yet - go back and give it one.
"""


_DIRECTOR_PROMPT = """You are the Creative Director for a brand's in-house designer.
Read the content and return ONE visual brief. Do not write copy. Do not pick an asset
source - that is resolved in code later. You only say WHAT the picture needs.

Pick `direction` from what the post IS, not from taste:
  editorial - a statement or announcement. Type in one half of the frame; the other
              half holds a picture when there is something to SHOW, and stays the
              brand's own ground when the sentence is the whole point. Ask for the
              picture through asset_need like any other - `none` here is a real
              answer and a bare editorial card is a good one.
  spotlight - one number is the point (7 agents, 40% faster). Like editorial it has
              a half for a picture of the thing being counted, and is just as right
              with none.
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

QUOTE THEM IN `founder_words` OR ANSWER EMPTY. Anything other than "" is a claim about
what the founder wrote, so put their own words in `founder_words` - the exact fragment,
copied, not paraphrased. It is checked against their request, and a claim that cannot be
quoted is dropped and the direction decides alone. Asked to answer this from "make a
branded image for the LinkedIn post", eight briefs in a row said "picture"; there is
nothing in that sentence to quote, which is the whole point.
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
  none         - type is the visual, no picture. Right whenever the words are the
                 whole idea, and never a fallback for not having thought of one.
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
             Name no surface that would carry letters - a screen, a sign, a
             badge, a label. See the letters rule below.
             AND NAME NO BODY. A figure is not a material: "humanoid form",
             "android", "translucent figure", "silhouette" all describe a person
             and will be drawn as one, however the sentence is phrased. This is
             the field it slips in through - a brief said "polished glass-like
             humanoid form" three lines above a rule forbidding figures, and the
             generator was right to follow the specific instruction. Reach for
             the object, the material or the structure instead.
  LENS     - how it is seen. Macro, shallow depth of field, cinematic, ultra clean,
             high polish, subtle grain.
  SPACE    - the composition: what sits where, what is near and what is far, what leads
             the eye. This is the field where several forms become one arrangement rather
             than a row. Say where NOT to put anything too, because type is composited
             over this afterwards and needs somewhere quiet to sit.
  GROUND   - what the subject sits against, named in the brand's own colours. Left
             unsaid, the generator reaches for studio grey and the brand survives only
             inside the object: a violet company came back as a purple ball on a grey
             floor. Say the ground, and say it in hex. One clean field, nothing floating
             in it - stray bokeh and lens flares are the generator filling a gap you
             left, and they read as machine-made.

{FRAME_RULES}
{METAPHOR_RULE}

THEIR VISUAL VOCABULARY, when it is given below, is how this company's ideas have already
been decided to look. It was derived from their own site - their nouns, their sentences,
their own flow - and written down once, so that two pictures made a month apart belong to
the same brand rather than to the same afternoon. Find the idea THIS post is about and
build the frame from the form beside it.

Where the post's idea is not in the list, the list still tells you how they see: match its
level of abstraction and the kind of thing it reaches for. Do not invent a different visual
world for one post because the list has no line for it.

THE PICTURE CARRIES THIS POST'S CLAIM, NOT THE COMPANY'S MOOD. Read the headline for what
it actually says happened - something completing, something existing in numbers, something
moving through a system, something held - and show that. The test is substitution: if this
picture would sit just as well on their last post, it carries nothing, and nobody would
miss it if it were swapped. Write a different one.

THE PICTURE IS ABOUT THIS COMPANY'S OWN WORK, NOT ABOUT TECHNOLOGY IN GENERAL. Under
WHAT THIS COMPANY DOES you have their own sentences, lifted off their own site. Read them
for the thing they actually make, and build the frame out of that. Ignored, this returns a
glass sphere, a brushed metal block, a blue disc and a cube - each competently lit, none of
them saying anything a competitor could not have posted the same day. The test: if swapping
in another company's logo would leave the picture just as fitting, it is about nothing.

Their own nouns are the subject. The thing they say they make - not the category it belongs
to - is what the camera is pointed at, rendered as material and light rather than as a
labelled box. A mood is not a subject, and every company has the same one.

ANSWER `distinct_set` FOR WHAT THE SET MEANS. true when the several things in the frame
stand for several DIFFERENT things - agents on a registry, listings in a marketplace, the
members of a roster. false when they are one thing repeated, which is what scale looks
like, or when there is only one subject. Identical copies read as infrastructure; the same
arrangement with each one different reads as a population, and those are not the same
picture. Answer for what the post is about, not for which looks better.

ANSWER `people` HONESTLY - it is the one that decides. true ONLY when the founder's
own request describes a scene with people in it. Not when the copy mentions agents,
users, teams, developers or customers; not when a figure would "bring it to life".
If you are answering true because the subject felt like it wanted a person, the
answer is false.

People belong in the frame when the FOUNDER asked for a scene with people in it - a launch
night, a room, a moment they described. That is a real instruction and it is theirs to
give. Reaching for figures on your own to illustrate a concept is not the same thing, and
it is the one to avoid. When a scene is called for, describe it with the same five things.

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
    "founder_words": "their exact words about the picture, copied; empty if none",
    "distinct_set": false,
    "people": false
  },
  "direction": "editorial|spotlight|product|quote|grid|photo",
  "composition_params": {}
}
""".replace("{FRAME_RULES}", FRAME_RULES).replace("{METAPHOR_RULE}", METAPHOR_RULE)


def direct(
    content: str,
    *,
    brand_voice: list[str] | None = None,
    palette: list[str] | None = None,
    ground: str = "",
    ink: str = "",
    typeface: str = "",
    vocabulary: list | None = None,
    figures: dict | None = None,
    stands_for: str = "",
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
        evidence_parts.append("ACCENTS (use these and no others): "
                              + ", ".join(str(c) for c in palette[:3]))
    if ground:
        # THE COLOUR THEIR PAGES ACTUALLY SIT ON, read off the live site. Without it the
        # only colours here were accents, and a brief told to name the ground in the
        # brand's own colours reached for a dark studio floor every time - five
        # near-black images for a company whose site is warm cream.
        evidence_parts.append(
            f"GROUND (the colour this company's own pages sit on): {ground}\n"
            f"The picture sits on THIS. It is not an accent and must not become the "
            f"subject's colour; it is the room the subject is photographed in. A light "
            f"ground means a lit scene - do not darken it for drama.")
    if ink:
        evidence_parts.append(f"INK (their body text, if anything needs to read as "
                              f"theirs): {ink}")
    if typeface:
        evidence_parts.append(f"THEIR TYPEFACE: {typeface}")
    if stands_for:
        # WHAT THE COMPANY IS FOR. The strategist writes this at signup and every writer
        # reads it; the component that decides what a picture SHOWS never did. A picture
        # built from colours and nouns alone can be accurate about a product and say
        # nothing about why it exists.
        evidence_parts.append(
            "WHAT THIS COMPANY STANDS FOR (their strategy, not a style note):\n"
            + stands_for[:900])
    if vocabulary:
        # DECIDED ONCE, FOR EVERY PICTURE. Without this the Director re-invented the
        # company's visual language on each call, so a brand's own posts had nothing in
        # common but a palette.
        lines = []
        for row in vocabulary[:9]:
            if isinstance(row, dict) and row.get("idea") and row.get("form"):
                lines.append(f"- {row['idea']}: {row['form']}")
        if lines:
            evidence_parts.append(
                "THEIR VISUAL VOCABULARY (already decided - use it):\n" + "\n".join(lines))
    if figures and figures.get("figures"):
        # THE NUMBERS THEIR OWN PAGE PUBLISHES, with the day they were read. A count in a
        # headline is whatever somebody typed; this is what the company says.
        said = ", ".join(f"{f.get('value')} {f.get('label')}"
                         for f in figures["figures"][:8] if isinstance(f, dict))
        if said:
            evidence_parts.append(
                f"WHAT THEIR OWN PAGE SAYS (read {figures.get('read_on') or 'recently'}"
                + (f", {figures['days_old']} days ago - a product moves, so treat these as "
                   f"the last known reading rather than as today's truth"
                   if figures.get("days_old", 0) > 21 else "")
                + f"): {said}\nA number in the copy that disagrees with these is out of "
                f"date - do not build the picture around it.")
    if brand_voice:
        # WHAT THEY MAKE, NOT HOW THEY SOUND. These are read off the company's own
        # site - the meta description first, then their headings and opening
        # paragraphs - so the sentence saying what the product IS is in here.
        # Labelled "THEIR WORDS" and referred to nowhere in the brief, it was a
        # block the Director had no job for, and the briefs it wrote could only
        # describe a mood. A mood is identical for every company, which is exactly
        # how the pictures came back.
        evidence_parts.append(
            "WHAT THIS COMPANY DOES, IN THEIR OWN WORDS (taken off their site - "
            "the subject of the picture is in here):\n"
            + "\n".join(f"- {v}" for v in brand_voice[:10]))
    try:
        raw = llm_json(_DIRECTOR_PROMPT, "\n\n".join(evidence_parts), max_tokens=800)
    except Exception as e:
        log.warning(f"creative director llm failed: {e}")
        return fallback
    if not isinstance(raw, dict) or not raw:
        return fallback
    # THE CLAIM IS CHECKED BEFORE THE SHAPE IS BUILT, because acting on it is what
    # `normalize_brief` does: "picture" forces the direction to `photo`, and clearing the
    # field afterwards would leave the layout it caused standing.
    _drop_unfounded_claim(raw, request, llm_json)
    brief = normalize_brief(raw, content=content)
    # THE OTHER EXPENSIVE CLAIM, for the same reason: one field among ten deciding
    # something the rest of the pipeline cannot undo - who is in the frame.
    brief["asset_need"]["people"] = _people_confirmed(
        brief["asset_need"].get("people"), request, llm_json)
    if site_url and not brief["asset_need"]["url"] and brief["asset_need"]["kind"] == "site_section":
        brief["asset_need"]["url"] = site_url
    return brief


def _drop_unfounded_claim(raw: dict, request: str, llm_json) -> None:
    """Clear `founder_asked` in place when the founder cannot be shown to have said it.

    Two gates, cheapest first. The quote costs nothing and settles the common case - there
    is nothing in "make a branded image for the LinkedIn post" to quote, and that sentence
    is what reaches the Director on almost every piece. What survives the quote is a claim
    with the words to back it, and whether those words are ABOUT the picture is a
    judgement, so it is asked as its own question.

    Mutates `raw` rather than the finished brief on purpose: the claim decides the layout
    inside `normalize_brief`, so it has to be gone before the shape is built.
    """
    if not isinstance(raw, dict):
        return
    need = raw.get("asset_need")
    if not isinstance(need, dict):
        return
    asked = str(need.get("founder_asked") or "").strip().lower()
    if asked not in ("picture", "generated_picture"):
        return
    quote = str(need.get("founder_words") or "").strip()
    if not _quote_is_theirs(quote, request):
        log.info("director claimed the founder asked for a picture and could not quote "
                 "them - the direction decides alone")
    elif not _picture_request_confirmed(asked, request, llm_json):
        log.info("director quoted the founder, and the quote is not about the picture - "
                 "the direction decides alone")
    else:
        return
    need["founder_asked"] = ""
    need["founder_words"] = ""


def _picture_request_confirmed(asked: str, request: str, llm_json) -> bool:
    """Check a `founder_asked` against the founder's request alone.

    This field decides the layout in code - "picture" forces `photo`, the one direction
    that puts a full-bleed photograph behind the words - and it is answered from text that
    is usually an internal sub-task rather than the founder speaking. Measured: handed
    "make a branded image for the LinkedIn post", eight briefs out of eight answered
    "picture", so every post in a set came back as one photographed object. The paragraph
    in the brief telling it that asking for a graphic is not asking for a picture loses to
    the word "image" sitting in the request.

    Re-asked on its own it is a much easier question, which is the same reason the people
    check next door exists. Fails closed: an unreadable answer leaves the direction to
    decide, which is what happens when nobody asked at all.
    """
    if asked not in ("picture", "generated_picture"):
        return True
    text = (request or "").strip()
    if not text:
        return False
    try:
        out = llm_json(
            "Answer one question about a request for an image.\n"
            "Did the person say anything about WHAT IS IN the picture? Commissioning a "
            "picture is not describing one: a request that only asks for an image, a "
            "graphic, a creative or a visual to go with a post says that they want one "
            "made and nothing whatever about its contents, and the answer there is "
            "false. It is true only where they said something about the frame itself - a "
            "scene, a subject, a thing to show, a real photograph rather than a designed "
            "ground, or that there should be no picture at all.\n"
            'Return ONLY: {"about_the_picture": true} or {"about_the_picture": false}',
            text[:1200], max_tokens=40)
        return bool(isinstance(out, dict) and out.get("about_the_picture") is True)
    except Exception as e:
        log.warning(f"picture-request check unavailable, letting the direction decide: {e}")
        return False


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
