"""Turning a digest back into the sections it was written in.

Alex is asked for a digest with labelled parts - what he DID, what comes NEXT, what NEEDS
the founder, what he ASSUMED - and he writes them. Then every channel flattened them again:
the email stripped the asterisks and sent a wall of plain text, and the app fed the whole
blob to a markdown renderer. So the one thing that makes a digest skimmable - "which of
this needs ME?" - was thrown away at the last step, and a founder had to read all of it to
find out that none of it needed them.

This is not guessing at natural language. The headings are OUR OWN protocol: the prompt
asks for them by name and the model writes them back. Reading them is reading a format we
defined, which is a different thing from sniffing a user's words for keywords.

Even so, a heading is recognised by SHAPE - a line that is entirely bold - rather than by
matching a list of known titles. The daily digest, the weekly review and the meeting briefs
all use different headings, the prompts get edited, and a title list would silently stop
recognising a section the day someone reworded it. Shape survives that; the known titles
only pick the TONE, and anything unrecognised still renders as a section.
"""

from __future__ import annotations

import re

#: A whole line that is nothing but bold text, with an optional bullet in front and an
#: optional " - explanation" after. Matches "• *Did*", "*Needs you* - decisions for you",
#: and the weekly review's "*1. Company summary*" without knowing any of them by name.
_HEADING = re.compile(r"^\s*[•\-\*•]?\s*\*\*?([^*\n]{2,60}?)\*\*?\s*(?:[-–—]\s*(.*))?$")

#: Emoji headings the signals use - "AT RISK", "THE RUN-UP" - which arrive as plain
#: uppercase lines rather than bold, because they were written by Python and not by Alex.
_SHOUTED = re.compile(r"^\s*([A-Z][A-Z' ]{3,40})\s*[-–—:]\s*(.*)$")

#: How each section should FEEL. Only the tone comes from here - an unknown heading still
#: renders, in the neutral tone, because a section nobody styled is a display gap where a
#: dropped section would be a lost message.
TONES: dict[str, str] = {
    "did": "done",
    "next": "plan",
    "needs you": "action",
    "assumed": "caveat",
    "since yesterday": "note",
    "at risk": "risk",
    "the run-up": "plan",
    "risks": "risk",
    "opportunities": "plan",
}

#: Sections whose content is a list of things the founder has to act on. Counted so the
#: email subject and the app can say "2 need you" without anyone reading the body.
ACTION_TONES = {"action", "risk"}


def _tone(title: str) -> str:
    """The tone for a heading, tolerant of how it happens to be worded.

    Matched by CONTAINMENT, not by equality, because the prompt keeps being tuned and the
    headings move with it - "Did" becomes "What I did", "Needs you" becomes "What needs
    you". Every one of those rewrites is an improvement to the digest, and an exact-match
    lookup would silently answer each of them by dropping the section to the neutral tone.
    A styling rule that quietly stops applying is worse than one that never did, because
    nothing fails; the founder just gets a greyer email and nobody knows why.

    Longest key first so "risks" cannot be claimed by a shorter key that also appears in it.
    """
    key = re.sub(r"^\d+[.)]\s*", "", title.strip().lower())
    for known in sorted(TONES, key=len, reverse=True):
        if known in key:
            return TONES[known]
    return "note"


def parse(digest: str) -> list[dict]:
    """Split a digest into `{title, tone, lines}`, in the order Alex wrote them.

    Anything before the first heading becomes an untitled opening section rather than
    being dropped. Alex often leads with a sentence of context, and losing it would make
    the digest start mid-thought.
    """
    sections: list[dict] = []
    current = {"title": "", "tone": "note", "lead": "", "lines": []}

    lines = (digest or "").splitlines()
    for i, raw in enumerate(lines):
        line = raw.rstrip()
        if not line.strip():
            if current["lines"]:
                current["lines"].append("")
            continue

        title = None
        m = _HEADING.match(line)
        if m and not _looks_like_content(line):
            title, trailing = m.group(1).strip(), (m.group(2) or "").strip()
        else:
            s = _SHOUTED.match(line)
            if s:
                title, trailing = s.group(1).strip().title(), (s.group(2) or "").strip()
            elif _bare_heading(line, lines[i + 1:]):
                title, trailing = line.strip().rstrip(":").strip(), ""

        if title:
            if current["lines"] or current["title"]:
                sections.append(_clean(current))
            # The text after a heading's dash introduces the section - "dated work sitting
            # behind something that has stopped:". Kept apart from the lines because it is
            # description, not an item, and counting it as one put a number in the subject
            # line that the body then contradicted.
            current = {"title": title, "tone": _tone(title),
                       "lead": trailing, "lines": []}
            continue

        current["lines"].append(line)

    if current["lines"] or current["title"]:
        sections.append(_clean(current))
    return [s for s in sections if s["lines"] or s["title"]]


#: A line that opens a list item: "- x", "• x", "* x", "1. x".
_ITEM_START = re.compile(r"^\s*(?:[-•*]|\d+[.)])\s+\S")


def _bare_heading(line: str, rest: list[str]) -> bool:
    """A section name written without its asterisks: short, unpunctuated, a name we ask for, an item under it."""
    text = line.strip().rstrip(":").strip()
    if (not text or len(text) > 40 or len(text.split()) > 5 or _ITEM_START.match(line)
            or text.endswith((".", "!", "?", ",", ";")) or "*" in text):
        return False
    low = text.lower()
    if not any(re.search(rf"\b{re.escape(known)}\b", low) for known in TONES):    # whole words: a sentence is not a name
        return False
    following = next((ln for ln in rest if ln.strip()), "")
    return bool(_ITEM_START.match(following))


def _looks_like_content(line: str) -> bool:
    """A bold run that is really a sentence, not a heading.

    "*Landing page* is blocked" matches the heading shape and is not one. The tell is
    length and punctuation: headings are short and do not end in a full stop, because
    nobody writes a section called "We should talk to the designer about the landing
    page." A sentence that survives this reads as an empty section, which is ugly but
    harmless - losing a real one would be neither.
    """
    stripped = line.strip().strip("•*- ")
    return len(stripped) > 60 or stripped.endswith((".", "!", "?"))


def _clean(section: dict) -> dict:
    lines = section["lines"]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    section["lines"] = lines
    return section


def action_count(sections: list[dict]) -> int:
    """How many things in here actually need the founder.

    Put in the subject line so the inbox itself answers "do I have to open this?". A
    digest that needs nothing is the common case and deserves to say so from the outside -
    otherwise every morning looks equally urgent and none of them get opened.
    """
    # Counted off blocks rather than raw lines, so there is ONE definition of "an item".
    # Counting lines made an indented explanation - the "Without it the demo page cannot
    # start." under a request - into a third thing needing the founder, which put a number
    # in the subject line that the body then contradicted.
    total = 0
    for s in to_blocks(sections):
        if s["tone"] not in ACTION_TONES:
            continue
        total += sum(1 for item in s["items"]
                     if item["html"].strip() and not item.get("lead"))
    return total


def is_unstructured(sections: list[dict]) -> bool:
    """True when the digest came back as prose - no labelled parts to read.

    The prompt asks for them and most days they arrive, but nothing enforces it, and a
    digest written as three paragraphs parses into one untitled block. That is not a
    formatting nicety: every count below is derived from the headings.
    """
    return not any((s.get("title") or "").strip() for s in sections)


def subject_for(base: str, sections: list[dict], *, waiting: int = 0) -> str:
    """The subject, which exists to answer "do I have to open this?" before it is opened.

    THE UNSTRUCTURED CASE IS NOT ZERO. Measured on real deliveries: four of five daily
    digests came back as prose with no headings, counted as zero actions, and went out
    saying "nothing needs you" - over a body whose own first line was "two approvals are
    waiting". The subject was not merely unhelpful, it was false, and it is the half a
    founder reads on a phone without opening anything.

    So "nothing needs you" is now only said when we actually looked and found nothing. When
    the shape never arrived we say nothing about counts, because not knowing and knowing
    there is nothing are different, and only one of them is safe to announce.

    When there ARE asks, name the first one rather than only the count. "2 things need you"
    is a badge; "Priya waiting 4d · +1 more" is a reason to open.

    And a digest that lists none is not the whole of it: `waiting` is what waits on the founder
    outside its text. An update listing only what Alex did went out as "nothing needs you" on a
    morning two requests waited on the founder.
    """
    if is_unstructured(sections):
        return base
    n = action_count(sections)
    if n <= 0 and waiting > 0:
        return f"{base} - {waiting} waiting for you"
    if n <= 0:
        return f"{base} - nothing needs you"
    hook = _subject_hook(sections)
    if hook:
        if n == 1:
            return f"{base} - {hook}"
        return f"{base} - {hook} · +{n - 1} more"
    return f"{base} - {n} thing{'s' if n != 1 else ''} need{'' if n != 1 else 's'} you"


def _subject_hook(sections: list[dict]) -> str:
    """First actionable line, shortened for an inbox subject."""
    for s in sections:
        if s.get("tone") not in ACTION_TONES:
            continue
        for line in s.get("lines") or []:
            text = re.sub(r"^\s*[-•*•]\s+", "", line or "").strip()
            if not text or len(text) < 8:
                continue
            # Drop soft prefixes the model loves.
            text = re.sub(
                r"^(please\s+|can you\s+|could you\s+|need(s)?\s+you\s+to\s+)",
                "", text, flags=re.I).strip()
            if len(text) > 52:
                text = text[:49].rstrip(" ,;:-") + "…"
            return text
    return ""


# ── rendering the parts that markdown cannot carry ───────────────────────────

_INLINE = re.compile(r"\*\*(.+?)\*\*|\*([^*\n]+?)\*|\[([^\]]+)\]\((https?://[^)\s]+)\)")


def inline_html(text: str) -> str:
    """Bold, italic and links, with everything else escaped.

    Escaping first and matching second, so a digest that quotes a customer's `<script>` or
    an ampersand in a company name cannot inject markup into the founder's inbox. The
    content here is model output built from third-party text, which is exactly the input
    you do not hand to an HTML template unescaped.
    """
    from html import escape

    safe = escape(text or "", quote=False)

    def swap(m: re.Match) -> str:
        if m.group(1) is not None:
            return f"<strong>{m.group(1)}</strong>"
        if m.group(2) is not None:
            return f"<em>{m.group(2)}</em>"
        return (f'<a href="{escape(m.group(4), quote=True)}" '
                f'style="color:#6D28D9;text-decoration:underline">{m.group(3)}</a>')

    return _INLINE.sub(swap, safe)


def to_blocks(sections: list[dict]) -> list[dict]:
    """Sections with their lines split into bullets and paragraphs, ready to render.

    Done here rather than in the template because a digest's lines are a mix - some are
    list items, some are prose, some are the indented continuation of the line above - and
    a template that guessed would either bullet everything or bullet nothing.
    """
    out = []
    for s in sections:
        items: list[dict] = []
        if s.get("lead"):
            items.append({"bullet": False, "lead": True, "html": inline_html(s["lead"])})
        for line in s["lines"]:
            if not line.strip():
                continue
            bullet = bool(re.match(r"^\s*[-•*•⚠✗▸·⛔▶]\s+", line))
            # Indented lines are continuations - the "is waiting on:" under a risk, the
            # "they said:" under a refusal. Kept attached so the reasoning stays with the
            # finding it belongs to instead of becoming a bullet of its own.
            nested = bool(re.match(r"^\s{3,}", line)) and not bullet
            text = re.sub(r"^\s*[-•*•]\s+", "", line).strip()
            if nested and items:
                items[-1].setdefault("detail", []).append(inline_html(text))
                continue
            items.append({"bullet": bullet, "html": inline_html(text)})
        out.append({**s, "items": items})
    return out
