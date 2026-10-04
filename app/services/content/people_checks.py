"""People and contact details have to come from somewhere.

The numbers gate (claim_checks) exists because a model told not to invent figures still
writes them. The same thing happens with people, and it is worse: asked for a prospect
list with nothing to find one in, the analyst returned ten companies each with a founder's
name, an email in the shape firstname.lastname@domain and a LinkedIn profile - a table that
reads as research and is a guess. An invented address is mail to a stranger or a bounce;
an invented name next to a real company is a claim about a real business.

So this is checked, not asked for: a person or a contact detail in the work has to appear
in something the agent actually read during the run. What "read" means is the caller's to
say - it passes the sources. Everything here is pure text comparison.
"""
from __future__ import annotations

import re

_EMAIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+\-]*@[A-Za-z0-9][A-Za-z0-9.\-]*\.[A-Za-z]{2,}")
#: A profile is identified by its slug; the scheme, "www." and a trailing slash are noise.
_PROFILE = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/([A-Za-z0-9\-_%.]+)", re.I)
#: International form only. A bare run of digits is a date, an id or a price far more often
#: than it is a phone number, and stripping those would damage honest work.
_PHONE = re.compile(r"\+\d[\d\s().\-]{7,17}\d")


def _squash(text: str) -> str:
    """Letters and digits only, lower-cased - "Hey Noah", "HeyNoah" and "hey-noah" are one."""
    return "".join(c for c in str(text or "").lower() if c.isalnum())


def contacts_in(text: str) -> list[str]:
    """Every email address, LinkedIn profile and international phone number in the text."""
    found: list[str] = []
    for pattern in (_EMAIL, _PROFILE, _PHONE):
        for m in pattern.finditer(text or ""):
            raw = m.group(0).rstrip(".,;:)")
            if raw not in found:
                found.append(raw)
    return found


def unsourced_contacts(text: str, sources: str) -> list[str]:
    """Contact details in `text` that appear nowhere in `sources`, exactly as written."""
    src = (sources or "").lower()
    src_digits = "".join(c for c in src if c.isdigit())
    out: list[str] = []
    for raw in contacts_in(text):
        low = raw.lower()
        if "@" in raw:
            known = low in src
        elif "linkedin.com/in/" in low:
            slug = _PROFILE.search(raw).group(1).lower().rstrip("/")
            known = f"linkedin.com/in/{slug}" in src
        else:
            digits = "".join(c for c in raw if c.isdigit())
            known = digits in src_digits
        if not known:
            out.append(raw)
    return out


def named_in(name: str, sources: str) -> bool:
    """Was this person named in what was read? Compared on letters and digits alone, so
    spacing, case and punctuation between the parts of a name do not matter."""
    key = _squash(name)
    return bool(key) and key in _squash(sources)


def unsourced_people(names: list[str], sources: str) -> list[str]:
    """The names that appear nowhere in the sources. A single word is never judged: a
    first name alone matches half of any long text and proves nothing either way."""
    squashed = _squash(sources)
    out: list[str] = []
    for name in names or []:
        text = " ".join(str(name or "").split())
        if len(text.split()) < 2 or text in out:
            continue
        if _squash(text) not in squashed:
            out.append(text)
    return out


def unsourced_organisations(names: list[str], sources: str) -> list[str]:
    """Companies named as ones to pursue that appear nowhere in the sources.

    The same test as for a person, with one difference: a company can be a single word
    ("Clay"), so single words are judged - but only from three letters up, since anything
    shorter is inside half the words in a long text and would always look found.
    """
    squashed = _squash(sources)
    out: list[str] = []
    for name in names or []:
        text = " ".join(str(name or "").split())
        key = _squash(text)
        if len(key) < 3 or text in out:
            continue
        if key not in squashed:
            out.append(text)
    return out


def without_lines(text: str, names: list[str]) -> str:
    """The text with every line that names one of them dropped.

    For a company that was never found, the whole entry goes - its row, its bullet - not
    just the name: the description, the location and the reason it "fits" were all written
    about something nobody read, and leaving them under a blank name is still the invention.
    """
    lows = [n.lower() for n in names if n]
    if not lows:
        return text or ""
    kept = [line for line in (text or "").split("\n")
            if not any(low in line.lower() for low in lows)]
    return "\n".join(kept)


def without(text: str, contacts: list[str], people: list[str], *, missing: str) -> str:
    """The text with those contact details and names replaced by `missing`.

    The last line of defence, after a rewrite has been asked for: whatever is still there
    is taken out by string, so the result does not depend on the rewrite having obeyed.
    Longest first, so "anna.lee@x.com" is not left as "anna.[missing]" by removing a
    shorter match inside it.
    """
    out = text or ""
    for item in sorted({*contacts, *people}, key=len, reverse=True):
        if item:
            out = re.sub(re.escape(item), missing, out, flags=re.I)
    return out
