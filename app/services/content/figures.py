"""Figures a reader takes as fact - an amount, a percentage, a count - read with their scale, so a
claim can be held to its source. Compared as digits alone, "$2.5 trillion" matched a source that said
"$2.5M"; read with its scale it is a million times larger, and not in the source at all."""

from __future__ import annotations

import re
from dataclasses import dataclass

#: Words and letters that scale the number before them.
_SCALES = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "mm": 1e6, "million": 1e6, "lakh": 1e5,
           "lakhs": 1e5, "crore": 1e7, "crores": 1e7, "cr": 1e7, "b": 1e9, "bn": 1e9, "billion": 1e9,
           "t": 1e12, "tn": 1e12, "trillion": 1e12}
_FIGURE = re.compile(
    r"(?P<cur>[$€£₹¥]|\b(?:USD|EUR|GBP|INR|Rs\.?)\s?)?"
    r"(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(?P<pct>%|percent\b|per\s?cent\b)"
    r"|\s?(?P<unit>thousand|million|billion|trillion|lakhs?|crores?|mn|bn|tn|mm|cr|[kmbt])\b)?",
    re.IGNORECASE)
#: How far a claim may round its source: "$4.8 billion" for "$4.75 billion", never a scale apart.
_TOLERANCE = 0.05


@dataclass(frozen=True)
class Figure:
    raw: str
    value: float
    percent: bool


def figures(text: str) -> list[Figure]:
    """The figures a reader takes as fact: any amount in a currency, any percentage, any scaled
    number, and any plain number of 100 or more that is not a year. "3 pillars" and "2024" are not
    claims of size; "448 staff" and "$185 million" are."""
    out: list[Figure] = []
    for m in _FIGURE.finditer(text or ""):
        num = float(m.group("num").replace(",", ""))
        unit = (m.group("unit") or "").lower()
        cur, pct = m.group("cur"), bool(m.group("pct"))
        if not (cur or pct or unit):
            if num < 100 or (1900 <= num <= 2100 and "." not in m.group("num")):
                continue
        # A single letter scales only an amount ("$2.5M"), never a bare number ("5 m away").
        if unit in {"k", "m", "b", "t"} and not cur:
            unit = ""
            if num < 100 and not pct:
                continue
        out.append(Figure(m.group(0).strip(), num * _SCALES.get(unit, 1.0), pct))
    return out


def _same(a: Figure, b: Figure) -> bool:
    if a.percent != b.percent:
        return False
    big = max(abs(a.value), abs(b.value)) or 1.0
    return abs(a.value - b.value) / big <= _TOLERANCE


def unsupported(claim: str, source: str) -> list[str]:
    """The figures in `claim` that `source` does not state, at their scale, as written in the claim."""
    found = figures(source)
    return [f.raw for f in figures(claim) if not any(_same(f, s) for s in found)]
