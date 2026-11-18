"""What a rewrite must carry over exactly, checked in code rather than asked for in a prompt.

A rewording may change any word except the ones that are facts: figures, links, email
addresses and names. Embedding similarity cannot see "Agentra" become "Zavoric" or 30%
become 35%, so these are compared as sets, before against after.
"""

from __future__ import annotations

import re

_URL = re.compile(r"(?:https?://|www\.)[^\s)\]>\"']+", re.I)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_LIST_MARKER = re.compile(r"(?m)^\s*(?:[-*+>]|\d+[.)])\s+")
_CAPITALISED = re.compile(r"[A-Z][A-Za-z0-9&'’-]*[A-Za-z0-9]")
#: A capital after one of these opens a sentence, a clause, a table cell or a link's words and
#: says nothing about names: "| Maintain |" in a table was sent back as a name in no source.
_OPENS = set(".!?:;\"“(—–-|[")
_NOT_NAMES = {"I'm", "I've", "I'll", "I'd", "OK", "FAQ", "FAQs", "DIY", "USA", "US", "TV",
              "PDF", "ID", "AM", "PM", "X-ray", "X-rays", "Dr", "Mr", "Mrs", "Ms", "Prof",
              # A day or month is a time, not a person or a brand; a claimed opening day is
              # the audit's to judge as a client claim.
              "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
              "January", "February", "March", "April", "June", "July", "August",
              "September", "October", "November", "December"}


def _strip_markup(text: str) -> str:
    text = _URL.sub(" ", _EMAIL.sub(" ", text or ""))
    return _LIST_MARKER.sub("", text).replace("**", "").replace("__", "")


def numbers(text: str) -> set[str]:
    """Figures, with thousands separators ignored: "1,500" and "1500" are one figure."""
    return {n.rstrip(".,").replace(",", "") for n in _NUMBER.findall(_strip_markup(text))}


def links(text: str) -> set[str]:
    return {u.rstrip(".,;:!?") for u in _URL.findall(text or "")}


def emails(text: str) -> set[str]:
    return set(_EMAIL.findall(text or ""))


def _token(word: str) -> str:
    return re.sub(r"['’]s$", "", word)


#: Words that open a sentence and are followed by a capital without being a name
#: ("Call NCA Excavating", "The Winchester office").
_OPENERS = set("""the a an in on at for our your this that these those when if call ask
contact get before after once then its it we you they most many some every each plan
check make keep use do is are can will with from by as so but and or not no why how
what where who""".split())
_INITIAL_BEFORE = re.compile(r"(?:^|\s)[A-Z]\.$")
#: "Dr. Patel": the full stop is the title's, and the word after it is a name. Read as a
#: sentence start, an invented dentist passed as nobody.
_TITLE_BEFORE = re.compile(r"(?:^|\s)(?:Dr|Mr|Mrs|Ms|Mx|Prof|Rev|Sr|Jr|St)\.$")
_NAME_NEXT = re.compile(r"\s+(?:[A-Z]\.|[A-Z][a-z])")


def names(text: str) -> set[str]:
    """Capitalised words that are not opening a sentence, any word with a capital or digit
    inside it (a brand, a model number), and a sentence-opening word followed directly by
    another name part ("Catherine S. Jesse"). Headings are skipped: title case there marks
    the heading, not a name."""
    out: set[str] = set()
    for line in _strip_markup(text).split("\n"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for m in _CAPITALISED.finditer(line):
            word = _token(m.group(0))
            if word in _NOT_NAMES:
                continue
            inner = bool(re.search(r"[A-Z0-9]", word[1:]))
            before = line[:m.start()].rstrip()
            # "S." is an initial, not the end of a sentence.
            opens = not before or (before[-1] in _OPENS and not _INITIAL_BEFORE.search(before)
                                   and not _TITLE_BEFORE.search(before))
            if opens and not inner and (word.lower() in _OPENERS
                                        or not _NAME_NEXT.match(line[m.end():])):
                continue
            out.add(word)
    return out


def _capitalised_anywhere(text: str) -> set[str]:
    return {_token(w) for w in _CAPITALISED.findall(text or "")}


def unknown_names(text: str, known: str) -> list[str]:
    """Names in `text` (see `names`) that appear nowhere in `known`, compared without
    case: a person, place or programme the writer brought in from nowhere."""
    low = (known or "").lower()
    return sorted(n for n in names(text)
                  if not re.search(rf"(?<![a-z0-9]){re.escape(n.lower())}(?![a-z0-9])", low))


def diff(before: str, after: str) -> list[str]:
    """Every fact the rewrite lost, changed or added; [] when it kept them all."""
    problems: list[str] = []
    for label, get in (("figure", numbers), ("link", links), ("email", emails)):
        was, now = get(before), get(after)
        problems += [f"{label} dropped: {x}" for x in sorted(was - now)]
        problems += [f"{label} added: {x}" for x in sorted(now - was)]
    kept = _capitalised_anywhere(after)
    problems += [f"name dropped: {n}" for n in sorted(names(before) - kept)]
    # Added means absent from the draft in any case, as unknown_names reads it: a rewrite
    # opening "Serving Winchester, VA..." brought in no name - the draft said "serving".
    low = (before or "").lower()
    problems += [f"name added: {n}" for n in sorted(names(after) - _capitalised_anywhere(before))
                 if not re.search(rf"(?<![a-z0-9]){re.escape(n.lower())}(?![a-z0-9])", low)]
    return problems
