"""Did the picture come back in the brand's colour, or the generator's favourite?

The brief names the palette. It said, in full: "Colour is drawn from #6f35b2, #ac64f7",
with the ground in hex and the composition described - and the generator returned a
cobalt-blue disc for a violet brand. Nothing downstream noticed, because the only check
that looks at the pixels asks whether the visible TEXT names another company. Colour was
briefed and never verified.

Verifying it needs no model. The image has pixels and the palette has hexes, so this is
arithmetic: find the largest genuinely-coloured area and measure how far its hue sits from
the nearest brand accent.

Two things this deliberately does NOT do, both learned by getting them wrong first:

  It does not judge a card with no large coloured area. A cream ground with dark type is
  a correct piece of work, and its only saturated pixels are the logo - about one percent
  of the frame. Judging on that failed two good cards on their own mark.

  It does not use a loose tolerance. Blue sits about forty degrees from violet, so forty
  degrees of slack lets through precisely the failure this exists to catch.
"""
from __future__ import annotations

from collections import Counter

from app.core.logger import get_logger
from app.services.content.colour import (hue_degrees, hue_distance, hsv, to_rgb)

log = get_logger(__name__)

#: How much of the frame a colour must cover before it counts as the subject's colour.
#: Below this there is nothing to judge - a mark, a rule, a highlight.
SUBJECT_SHARE = 0.05

#: Blue is about 40 degrees from violet. The tolerance has to be tighter than the
#: distance between the colour asked for and the colour that keeps arriving instead.
HUE_TOLERANCE = 28

#: Saturated enough to read as a colour, and bright enough to be seen. Deep shadow is
#: not the subject's colour however saturated it measures.
_MIN_SAT = 0.25
_MIN_VAL = 0.18


def colour_verdict(image_path: str, accents: list[str], *,
                   sample: int = 140) -> dict | None:
    """How the picture's own colour compares with the brand's.

    Returns None when there is nothing to judge - no file, no palette, or no colour
    covering enough of the frame to be the subject. Otherwise a dict with the dominant
    hue, the share of frame it covers, how many degrees it sits from the nearest accent,
    and whether that is beyond tolerance.
    """
    brand = [hue_degrees(rgb) for rgb in
             (to_rgb(a) for a in (accents or [])) if rgb]
    if not brand:
        return None
    try:
        from PIL import Image
        with Image.open(image_path) as im:
            im = im.convert("RGB")
            im.thumbnail((sample, sample))
            px = list(im.get_flattened_data() if hasattr(im, "get_flattened_data")
                      else im.getdata())
    except Exception as e:
        log.debug(f"colour check skipped for {image_path}: {e}")
        return None
    if not px:
        return None

    buckets: Counter = Counter()
    for p in px:
        h, s, v = hsv(p)
        if s >= _MIN_SAT and v >= _MIN_VAL:
            buckets[round(h * 360 / 12) * 12] += 1
    if not buckets:
        return None
    hue, n = buckets.most_common(1)[0]
    share = n / len(px)
    if share < SUBJECT_SHARE:
        return None

    off = min(hue_distance(hue, b) for b in brand)
    return {"hue": hue, "share": round(share, 3), "degrees_off": round(off, 1),
            "off_brand": off > HUE_TOLERANCE}


def colour_note(verdict: dict | None, accents: list[str]) -> str:
    """A line for the generator saying what came back and what was asked for."""
    if not verdict or not verdict.get("off_brand"):
        return ""
    return (
        f"THE LAST ATTEMPT CAME BACK THE WRONG COLOUR. Its subject filled "
        f"{int(verdict['share'] * 100)}% of the frame at hue {verdict['hue']}deg, which is "
        f"{verdict['degrees_off']}deg away from {', '.join(accents[:2])}. Make the subject "
        f"itself {accents[0]} - not a neighbouring colour, not a tint of it, and not a "
        f"colour that merely goes well with it."
    )

#: Hue bands, named the way a person would say them. A generator understands "deep
#: violet"; it does not understand #6f35b2, and when a hex appears in a prompt it draws
#: the characters - a backdrop came back with "AC64F" lettered across it.
_HUE_NAMES = (
    (15, "red"), (40, "orange"), (65, "amber"), (95, "yellow-green"),
    (150, "green"), (185, "teal"), (215, "blue"), (255, "indigo"),
    (290, "violet"), (330, "magenta"), (360, "red"),
)


def colour_words(hex_value: str) -> str:
    """A hex as a phrase a generator can act on: "deep violet", "pale amber"."""
    rgb = to_rgb(hex_value)
    if not rgb:
        return ""
    h, sat, val = hsv(rgb)
    hue = h * 360
    # A colour has to be both saturated enough AND bright enough to have a hue worth
    # naming. Saturation alone is not the test: #0d0d0f measures 0.13 saturated on a
    # value of 0.06 and came back "deep indigo", which is a confident description of
    # black. Below either bar, say the lightness - the only thing that is true.
    if sat < 0.18 or val < 0.16 or (val > 0.93 and sat < 0.25):
        return ("near-black" if val < 0.2 else "dark grey" if val < 0.45
                else "warm off-white" if val > 0.9 else "light grey")
    name = next(n for edge, n in _HUE_NAMES if hue <= edge)
    if val < 0.45:
        weight = "deep"
    elif val > 0.85 and sat < 0.45:
        weight = "pale"
    elif sat > 0.7:
        weight = "vivid"
    else:
        weight = "soft"
    return f"{weight} {name}"


def palette_words(hexes: list) -> str:
    """The palette as words, in order, with nothing that looks like a code to letter."""
    seen, out = set(), []
    for h in hexes or []:
        w = colour_words(h)
        if w and w not in seen:
            seen.add(w)
            out.append(w)
    return ", ".join(out)

def has_people(image_path: str) -> bool | None:
    """Is there a human figure in this frame?

    True, False, or None when nothing could look - and None must not be treated as False.
    A check that cannot see should not clear a picture; it should say it could not tell.

    Asked as one narrow question rather than "describe this", because a description
    invites the model to be helpful about everything and the answer gets buried. The
    failure it exists to catch is specific: a body, a silhouette, a pair of hands - the
    thing generators reach for whenever a prompt mentions agents, teams or users.
    """
    if not image_path:
        return None
    try:
        import base64
        from pathlib import Path
        from app.core.vision import describe_image

        p = Path(image_path)
        if not p.is_file():
            return None
        data = "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode()
        question = (
            "Look at this image. Is a RECOGNISABLE HUMAN OR HUMANOID BODY present - a "
            "torso, limbs, a head, a face, a hand, or a full standing figure?\n"
            "Answer YES only if you could point at it and say 'that is a person'.\n"
            "Answer NO for anything abstract: glowing lines, circuit traces, wires, "
            "branching patterns, geometric shapes, a sphere, a sculpture, a device, a "
            "logo, an icon. Patterns that merely branch like a limb are NO.\n"
            "First line: YES or NO. Second line: what you saw, in a few words.")
        answer = describe_image(data, question)
    except Exception as e:
        log.debug(f"people check skipped: {e}")
        return None
    if not answer or answer.startswith("["):
        return None

    def verdict(text: str) -> bool | None:
        head = (text or "").strip().splitlines()[0].strip().upper()
        if head.startswith("YES"):
            return True
        if head.startswith("NO"):
            return False
        return None

    first = verdict(answer)
    if first is not True:
        return first

    # ASK AGAIN BEFORE ACTING ON A YES. One model calling an ambiguous shape a person is
    # a guess - a glass ball of circuit traces was called one. The same model saying it
    # twice about the same picture is a finding. Only a positive pays for this.
    try:
        second = verdict(describe_image(data, question))
    except Exception as e:
        log.debug(f"people check second opinion skipped: {e}")
        return None
    if second is True:
        return True
    log.info(f"people check disagreed with itself - treating as no figure "
             f"({str(answer).strip().splitlines()[-1][:60]})")
    return False

def has_lettering(image_path: str) -> bool | None:
    """Does anything in this frame READ - a word, a number, a letterform?

    True, False, or None when nothing could look; None must not be read as False.

    This is the failure that has cost the most and the only one with no result check: the
    brief forbids letters at length, the backdrop prompt repeats it, the vocabulary is
    filtered for anything that could carry type - and a card still went out with "Muia
    Coct" across the top, after a badge reading "ac64f" and a disc stamped B. Every layer
    said it and nothing looked.

    Asked twice before a yes is believed, like the figure check next door: a bright edge
    or a machined groove can be called a letter by one pass, and discarding a good picture
    is its own cost.
    """
    if not image_path:
        return None
    try:
        import base64
        from pathlib import Path
        from app.core.vision import describe_image

        p = Path(image_path)
        if not p.is_file():
            return None
        data = "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode()
        question = (
            "Look at this image. Does ANY part of it read as writing - a letter, a word, "
            "a number, or a shape clearly imitating type, even if the word is nonsense or "
            "misspelled?\n"
            "Answer YES if you could point at it and say 'those are letters', including "
            "text that is blurred, partial, cut off at an edge, or written on an object.\n"
            "Answer NO for anything that is not type: grooves, seams, edges, panel lines, "
            "reflections, textures, patterns, a logo-like shape with no letterforms in "
            "it.\n"
            "First line: YES or NO. Second line: what you saw, in a few words.")
        answer = describe_image(data, question)
    except Exception as e:
        log.debug(f"lettering check skipped: {e}")
        return None
    if not answer or answer.startswith("["):
        return None

    def verdict(text: str) -> bool | None:
        head = (text or "").strip().splitlines()[0].strip().upper()
        if head.startswith("YES"):
            return True
        if head.startswith("NO"):
            return False
        return None

    first = verdict(answer)
    if first is not True:
        return first
    try:
        second = verdict(describe_image(data, question))
    except Exception as e:
        log.debug(f"lettering check second opinion skipped: {e}")
        return None
    if second is True:
        log.info(f"lettering found in a frame that forbids it "
                 f"({str(answer).strip().splitlines()[-1][:60]})")
        return True
    log.info("lettering check disagreed with itself - treating as clean")
    return False


#: Surfaces whose job is to carry characters. Not a ban on machines - a payroll company's
#: picture may well have a terminal in it - but on the one thing no generator can draw.
#: Asked for a badge reading "Pay per call" this one produced "ac64f" glowing in the
#: middle of a post, and a screen "displaying a live readout" is the same request in
#: politer words.
_LETTERED_SURFACES = (
    # Surfaces that hold characters.
    # WHAT SHOWS CONTENT, not what is engineered. "control panel" and "displaying a"
    # came off this list: a control panel is a physical thing with no text on it, and
    # "displaying a" caught "displaying a soft glow". Banning structure is how every
    # picture became a featureless blob.
    "screen displaying", "screen showing", "display showing", "readout",
    "dashboard", "user interface", "label reading", "sign reading", "nameplate",
    # And SHAPES WHOSE JOB IS TO SIGNIFY, which fail the same way. Asked for "a stylized
    # call-icon arrow flowing into a token", the generator drew a fat purple hook that
    # reads as the letter U - because an icon is a glyph, and a glyph is the one thing
    # these models cannot draw. The frame already forbids symbols; the brief asked for
    # one in a word the check did not know.
    "icon", "glyph", "symbol", "pictogram", "emblem", "insignia",
)

#: A brief is allowed to say the thing is NOT there, and most good ones do - "no
#: lettering", "without a readout". Matching the word inside its own prohibition would
#: fire the correction on the briefs that got it right.
_NEGATIONS = ("no ", "not ", "never ", "without ", "free of ", "avoid ", "nothing ")


def lettered_surface_words_in(prompt: str) -> list[str]:
    """The signifying things a brief is carrying, when nothing in the frame may signify.

    Two kinds, one failure: a surface whose job is to display characters, and a shape whose
    job is to stand for something. Both come back as malformed type.

    A brief that says "a sensor panel displaying a live temperature readout" and then "no
    writing anywhere" is two instructions that cannot both hold, and the generator follows
    the specific one - the same contradiction, and the same reading of it, as a body named
    in MATERIAL while `people` is false.
    """
    return _named_not_forbidden((prompt or "").lower(), _LETTERED_SURFACES)


def _named_not_forbidden(low: str, words) -> list:
    """The words a text NAMES, ignoring the ones it names in order to forbid them.

    Both checks need this and only one of them had it, so "no hand-held devices" was a
    fault to one reader and correct to the other.
    """
    found = []
    for word in words:
        at = low.find(word)
        while at != -1:
            if not any(n in low[max(0, at - 16):at] for n in _NEGATIONS):
                found.append(word.strip())
                break
            at = low.find(word, at + 1)
    return found


#: Words that describe a body however the sentence is built. Not a style filter - each of
#: these IS a person, and a brief carrying one while `people` is false is contradicting
#: itself rather than expressing a preference.
_BODY_WORDS = (
    "humanoid", "human form", "human figure", "android", "cyborg", "mannequin",
    "silhouette of a", "a silhouette", "figure of a person", "human body",
    "person standing", "people standing", "a man ", "a woman ", "hands holding",
    "a hand holding",
    # A BODY PART INSIDE A COMPOUND. "a hand-held device" names a hand as plainly as "a
    # hand holding a device" does, and the space in "a hand " walked straight past it -
    # it survived into a stored vocabulary, where it would have been read by every brief
    # for this company. Not another phrasing of the same idea: the same word, hyphenated.
    "hand-held", "handheld", "hand held",
)


def figure_words_in(prompt: str) -> list[str]:
    """The body-words a brief is carrying, when it was supposed to carry none.

    Checked before generating rather than after. A brief that says "polished glass-like
    humanoid form" and then "no figures of any kind" is not a close call - it is two
    instructions that cannot both hold, and the generator will follow the specific one.
    Noticing costs nothing; generating and then looking costs an image and a vision call.
    """
    low = (prompt or "").lower()
    # THE SAME NEGATION GUARD ITS NEIGHBOUR HAS. A brief that says "no hand-held devices"
    # is obeying the rule, and firing on it sends a correction to a prompt that was
    # already right - which is how a good line gets rewritten into a worse one.
    return _named_not_forbidden(low, _BODY_WORDS)
