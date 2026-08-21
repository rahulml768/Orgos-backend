"""Turning approved messages into reusable wording, and recognising when two are the same.

Two questions live here, and they turn out to be the same question:

  "Are these five approvals the SAME email?"  - so an offer to automate is about wording
                                                the founder really has approved five times,
                                                not about five different emails that happen
                                                to share a subject line.
  "Which parts should become variables?"      - so a playbook holds the approved sentence
                                                and leaves holes only where things move.

Both are answered by stripping out what always changes - dates, times, addresses, numbers,
links - and looking at what is left. Structural, with no vocabulary to maintain: a
placeholder detector built from a word list is wrong in both directions forever, which is
the lesson `_has_placeholder_data` already learned the hard way.

Names are the one moving part with no shape of its own, so they are not stripped. Two
messages differing only by a name stay ALMOST identical, and `is_same_shape` compares by
similarity rather than equality for exactly that reason.
"""

from __future__ import annotations

import difflib
import re

#: Ordered: the greedier patterns run first so a date inside a longer string is not half
#: eaten by the number rule.
_MOVING_PARTS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"https?://\S+|\bwww\.\S+", re.I), "«url»"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"), "«email»"),
    # 2026-08-07, 07/08/2026, 7 Aug 2026, August 7
    (re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b"), "«date»"),
    (re.compile(r"\b\d{1,2}\s+\w{3,9}\s+\d{4}\b|\b\w{3,9}\s+\d{1,2}(st|nd|rd|th)?\b", re.I),
     "«date»"),
    # 3pm, 15:00, 3:30 PM
    (re.compile(r"\b\d{1,2}:\d{2}\s*(am|pm)?\b|\b\d{1,2}\s*(am|pm)\b", re.I), "«time»"),
    (re.compile(r"[+]?\d[\d\s()-]{7,}\d"), "«phone»"),
    (re.compile(r"[₹$€£]\s?[\d,]+(\.\d+)?|\b[\d,]+(\.\d+)?\s?%"), "«amount»"),
    (re.compile(r"\b\d[\d,]*(\.\d+)?\b"), "«number»"),
]

#: How alike two skeletons must be to count as the same wording. High on purpose: the
#: point is "this exact message again", and a loose threshold would group a meeting
#: confirmation with a meeting cancellation and offer to automate the pair.
SAME_SHAPE_RATIO = 0.88


def skeleton(text: str) -> str:
    """The message with everything that always moves replaced by a marker.

    Two confirmations sent to different people on different days collapse to the same
    skeleton, which is what lets "you've approved this five times" be a claim about the
    wording rather than about the topic.
    """
    out = (text or "").strip()
    for pattern, marker in _MOVING_PARTS:
        out = pattern.sub(marker, out)
    # Whitespace is not content. Without this, one message wrapped differently from
    # another reads as a different message.
    return re.sub(r"\s+", " ", out).strip().lower()


def message_skeleton(props: dict) -> str:
    """The skeleton of an outbound action, from whichever fields carry its words.

    Field names differ per provider (subject/body, text, message), so this takes the
    string fields rather than naming them - a provider added later needs no change here.
    Recipients are excluded: who it went to is exactly the part that varies.
    """
    parts: list[str] = []
    for key in sorted(props or {}):
        if key.lower() in ("to", "cc", "bcc", "recipient", "recipients", "channel", "email"):
            continue
        value = (props or {})[key]
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
    return skeleton("\n".join(parts))


def is_same_shape(a: str, b: str, ratio: float = SAME_SHAPE_RATIO) -> bool:
    """Is this the same wording as that, allowing for the parts with no shape?

    Compared by similarity rather than equality because a name is a moving part that
    cannot be detected structurally - "Hi Dana" and "Hi Adam" are the same message, and
    stripping every capitalised word to pretend otherwise would eat "Monday" and the
    first word of every sentence with it.
    """
    if not a or not b:
        return False
    if a == b:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= ratio


def extract_variables(template: str) -> list[str]:
    """The {{names}} a playbook expects, in the order they first appear."""
    seen: list[str] = []
    for match in re.finditer(r"\{\{\s*([\w.-]{1,40})\s*\}\}", template or ""):
        name = match.group(1).strip()
        if name and name not in seen:
            seen.append(name)
    return seen


def fill(template: str, variables: dict) -> tuple[str, list[str]]:
    """Substitute {{variables}}. Returns (filled, still_missing).

    Missing names are reported rather than blanked: a half-filled template that goes out
    reading "Hi {{name}}" is the exact failure the placeholder gate exists to stop, and
    silently deleting the hole would only make it "Hi ," instead.
    """
    missing: list[str] = []

    def swap(match: re.Match) -> str:
        name = match.group(1).strip()
        value = (variables or {}).get(name)
        if value is None or str(value).strip() == "":
            missing.append(name)
            return match.group(0)
        return str(value)

    filled = re.sub(r"\{\{\s*([\w.-]{1,40})\s*\}\}", swap, template or "")
    return filled, list(dict.fromkeys(missing))
