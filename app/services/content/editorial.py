"""Editorial checks a detector score cannot stand in for.

A local AI-likeness estimate scores sentences one at a time, so the same phrase, the same
point or the same sentence shape repeated across a piece does not move it: a short
revision scored 4% and still read as repetitive. These checks are counted, not judged,
so a rewriter cannot talk its way past them:

  repeated phrases     a 3-6 word phrase used again and again (keywords and names excluded
                       - those are meant to recur)
  near-duplicates      two sentences saying the same thing in nearly the same words
  repeated openers     sentence after sentence starting the same way

`review` returns the verdict with every finding quoted, so a fix can target exactly the
paragraphs that hold them.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

_STOP = set("""
a about above after again against all am an and any are as at be because been before being
below between both but by can could did do does doing down during each few for from further
had has have having he her here hers him his how i if in into is it its itself just let me
more most my no nor not now of off on once only or other our ours out over own same she
should so some such than that the their them then there these they this those through to
too under until up very was we were what when where which while who whom why will with would
you your yours yourself also get got may might much must one ones re s t ll ve d m don isn
aren wasn weren won doesn didn can't won't don't it's that's there's you're you'll you've
we're we'll they're
""".split())
_WORD = re.compile(r"[a-z0-9]+(?:['’][a-z]+)?")
_LIST_MARKER = re.compile(r"^(?:[-*+>]|\d+[.)])\s+")


@dataclass(frozen=True)
class Finding:
    kind: str            # repeated_phrase | near_duplicate | repeated_opener
    quote: str           # text to find in the piece
    count: int = 0
    detail: str = ""
    blocking: bool = True  # False: worth varying, not a reason to hold the piece back


@dataclass(frozen=True)
class EditorialReport:
    passed: bool
    findings: tuple = ()
    words: int = 0
    metrics: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"passed": self.passed, "words": self.words, "metrics": self.metrics,
                "findings": [f.__dict__ for f in self.findings]}

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if f.blocking]

    def summary(self) -> str:
        if self.passed:
            return "Editorial check: no repetition found."
        kinds = Counter(f.kind.replace("_", " ") for f in self.blocking)
        return ("Editorial check: needs revision - "
                + ", ".join(f"{n} {k}{'s' if n > 1 else ''}" for k, n in kinds.items()) + ".")


def prose_units(text: str) -> list[str]:
    """Paragraphs of prose: headings dropped, list markers and emphasis removed."""
    out = []
    for block in re.split(r"\n\s*\n", text or ""):
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()
                 and not ln.strip().startswith(("#", "|"))]
        if lines:
            out.append(" ".join(_LIST_MARKER.sub("", ln).replace("**", "").replace("__", "")
                                for ln in lines))
    return out


def _sentences(paragraph: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", paragraph) if s.strip()]


#: A sentence of this many words or fewer reads as a fragment that breaks the flow
#: ("Call first.", "That matters.", "Sounds easy."). The founder asked for complete,
#: flowing sentences with smooth transitions, so these are sent back to be joined.
FRAGMENT_WORDS = 4


def fragments(text: str) -> list[str]:
    """Prose sentences of FRAGMENT_WORDS words or fewer. Headings, tables, list items and
    a bold lead-in label ("**Services under one roof.** Ask...") are page structure, not
    sentences; "Dr." and initials do not end one."""
    from app.services.content.content_quality import _split_sentences
    found = []
    for block in re.split(r"\n\s*\n", text or ""):
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        prose = [ln for ln in lines
                 if not ln.startswith(("#", "|")) and not _LIST_MARKER.match(ln)]
        if not prose:
            continue
        paragraph = re.sub(r"^(?:\*\*|__)[^*_]+(?:\*\*|__)\s*", "", " ".join(prose))
        for sentence in _split_sentences(paragraph.replace("**", "").replace("__", "")):
            words = [w for w in sentence.split() if re.search(r"[A-Za-z0-9]", w)]
            if 0 < len(words) <= FRAGMENT_WORDS:
                found.append(sentence)
    return found


def _words(text: str) -> list[str]:
    return _WORD.findall((text or "").lower().replace("’", "'"))


def _protected(keywords, names) -> list[list[str]]:
    return [w for w in (_words(k) for k in list(keywords or []) + list(names or [])) if w]


def _inside(gram: tuple, phrases: list[list[str]]) -> bool:
    n = len(gram)
    return any(tuple(p[i:i + n]) == gram for p in phrases for i in range(len(p) - n + 1))


def _repeated_phrases(units: list[str], limit: int, protected) -> list[Finding]:
    """Maximal 3-6 word phrases with two or more content words, used `limit`+ times, one
    per family (the longest). In a long piece a 3-word phrase is often the topic itself
    ("a new driveway"), so it blocks only one use later than a longer phrase does."""
    counts: Counter = Counter()
    for unit in units:
        for sentence in _sentences(unit):
            words = _words(sentence)
            for n in range(3, 7):
                for i in range(len(words) - n + 1):
                    gram = tuple(words[i:i + n])
                    if sum(w not in _STOP for w in gram) >= 2 and not _inside(gram, protected):
                        counts[gram] += 1
    repeated = {g: c for g, c in counts.items() if c >= limit}

    def within(g: tuple, o: tuple) -> bool:
        return len(o) > len(g) and any(o[i:i + len(g)] == g for i in range(len(o) - len(g) + 1))

    reported: list[tuple] = []
    for g in sorted(repeated, key=lambda g: (-len(g), -repeated[g])):
        if not any(within(g, o) for o in reported):
            reported.append(g)
    reported.sort(key=lambda g: (-repeated[g], -len(g)))
    short_piece = limit <= 2
    return [Finding("repeated_phrase", " ".join(g), repeated[g],
                    f'"{" ".join(g)}" appears {repeated[g]} times',
                    blocking=short_piece or len(g) >= 4 or repeated[g] > limit)
            for g in reported[:12]]


def _near_duplicates(units: list[str]) -> list[Finding]:
    sents = [s for u in units for s in _sentences(u)]
    bags = [set(w for w in _words(s) if w not in _STOP) for s in sents]
    out, seen = [], set()
    for i in range(len(sents)):
        if len(bags[i]) < 6:
            continue
        for j in range(i + 1, len(sents)):
            if len(bags[j]) < 6 or j in seen:
                continue
            overlap = len(bags[i] & bags[j]) / len(bags[i] | bags[j])
            if overlap >= 0.6:
                seen.add(j)
                out.append(Finding("near_duplicate", sents[j], 2,
                                   f'repeats "{sents[i][:120]}"'))
    return out[:8]


def _repeated_openers(units: list[str]) -> list[Finding]:
    sents = [s for u in units for s in _sentences(u)]
    openers: dict[tuple, list[str]] = defaultdict(list)
    for s in sents:
        words = _words(s)
        if len(words) >= 4:
            openers[tuple(words[:2])].append(s)
    floor = max(3, math.ceil(len(sents) * 0.08))
    return [Finding("repeated_opener", group[-1], len(group),
                    f'{len(group)} sentences open with "{" ".join(key)}"')
            for key, group in openers.items() if len(group) >= floor][:6]


def phrase_limit(words: int) -> int:
    """How often a phrase may recur before it reads as repetition: twice is already
    noticeable in a paragraph; a long article gets one more use per ~800 words."""
    return 2 if words < 300 else 3 + max(0, (words - 1200) // 800)


def review(text: str, *, keywords=(), names=()) -> EditorialReport:
    units = prose_units(text)
    words = sum(len(_words(u)) for u in units)
    if words < 25:
        return EditorialReport(True, (), words, {"skipped": "too short to judge"})
    protected = _protected(keywords, names)
    findings = (_repeated_phrases(units, phrase_limit(words), protected)
                + _near_duplicates(units) + _repeated_openers(units))
    blocking = [f for f in findings if f.blocking]
    metrics = {"repeated_phrases": sum(f.kind == "repeated_phrase" for f in blocking),
               "near_duplicates": sum(f.kind == "near_duplicate" for f in blocking),
               "repeated_openers": sum(f.kind == "repeated_opener" for f in blocking),
               "advisory": len(findings) - len(blocking),
               "phrase_limit": phrase_limit(words)}
    return EditorialReport(not blocking, tuple(findings), words, metrics)


def issues(report: EditorialReport) -> tuple[list[str], list[str]]:
    """(blocking, advisory) findings as editor instructions."""
    def say(f: Finding) -> str:
        if f.kind == "repeated_phrase":
            return (f'Repetition: "{f.quote}" appears {f.count} times - keep the clearest '
                    "use and reword or cut the others.")
        if f.kind == "near_duplicate":
            return f'Near-duplicate sentence: "{f.quote}" {f.detail} - cut it or merge them.'
        return f'Repeated opener: {f.detail} - vary how those sentences start.'
    return ([say(f) for f in report.findings if f.blocking],
            [say(f) for f in report.findings if not f.blocking])


#: A form of "to be" followed by a past participle: "is required", "was torn down",
#: "are being hauled". Adjectives that look like participles ("is interested") slip in
#: now and then; the limit below allows for that.
_PASSIVE = re.compile(
    r"\b(?:is|are|was|were|be|been|being|gets?|got)\s+(?:\w+ly\s+)?"
    r"(?:\w+ed|built|done|made|taken|given|found|seen|known|left|kept|held|sold|paid|"
    r"brought|thought|told|shown|torn|broken|thrown|driven|written|chosen|put|set|cut|"
    r"laid|dug|hit|run|spent|lost)\b",
    re.I)
#: Share of prose sentences that may be passive. The client's own published posts ran at
#: 1-4%; our drafts at 9-13% read indirect to their editor.
PASSIVE_LIMIT = 0.08


def passive_sentences(text: str) -> list[str]:
    return [s for u in prose_units(text) for s in _sentences(u) if _PASSIVE.search(s)]


#: Words a search engine reads past. People type "family dental care simi valley"; a
#: sentence carries it as "family dental care in Simi Valley, CA". Either one counts.
_GLUE = r"(?:in|at|near|for|of|the|a|an|and|to|your|our|with)"


def _keyword_re(keyword: str) -> re.Pattern | None:
    words = re.findall(r"[a-z0-9]+(?:[-'’][a-z0-9]+)*",
                       re.sub(r"[‑‐–]", "-", (keyword or "").lower()))
    if not words:
        return None
    gap = rf"[\s,]+(?:{_GLUE}[\s,]+)?"
    return re.compile(r"(?<![a-z0-9])" + gap.join(re.escape(w) for w in words)
                      + r"(?![a-z0-9])")


def keyword_counts(text: str, keywords) -> dict[str, int]:
    """How often each keyword appears: case- and hyphen-insensitive, and a small word
    ("in", "for", "the") between its words or a comma before a state is read past."""
    low = re.sub(r"[‑‐–]", "-", (text or "").lower())
    out = {}
    for k in keywords or []:
        pattern = _keyword_re(str(k))
        out[k] = len(pattern.findall(low)) if pattern else 0
    return out


def constraints(text: str, request: str, target: int | None = None,
                ceiling: int | None = None) -> list[str]:
    """Observable brief requirements, checked without asking a model to count. Without a
    length in the request, `target` is the writer's floor and `ceiling` its limit."""
    from app.agents.reply_constraints import reply_word_range
    issues = []
    span = reply_word_range(request)
    words = len(text.split())
    if span and not span[0] <= words <= span[1]:
        issues.append(f"Length is {words} words; required {span[0]}–{span[1]}.")
    elif span is None and target and words < int(target * .9):
        issues.append(f"Length is {words} words; at least {int(target * .9)} required.")
    elif span is None and ceiling and words > ceiling:
        issues.append(f"Length is {words} words; at most {ceiling} allowed - cut filler "
                      "and repeated points, not the facts.")
    if re.search(r"\b(?:one|single|1)\s+(?:connected\s+)?paragraph\b", request, re.I):
        if "\n" in text.strip() or text.lstrip().startswith("#"):
            issues.append("Return one paragraph without headings.")
    number = re.search(r"\b(\d+|one|two|three|four|five|six)\s+(?:useful\s+)?"
                       r"(?:section headings|sections)\b", request, re.I)
    if number:
        raw = number[1].lower()
        wanted = (int(raw) if raw.isdigit()
                  else ["one", "two", "three", "four", "five", "six"].index(raw) + 1)
        if len(re.findall(r"(?m)^##\s+", text)) != wanted:
            issues.append(f"Use exactly {wanted} body section headings.")
    ending = re.search(r"\bend\s+(?:(?:the\s+)?(?:article|paragraph)\s+)?(?:exactly\s*)?:"
                       r"\s*[\"“]?([^\n]+?[.!?])", request, re.I)
    if ending and not text.rstrip().endswith(ending[1]):
        issues.append(f"End exactly with this plain text: {ending[1]}")
    if re.search(r"(?i)(?:AI status|AI detector estimate|independent detector results)\s*:", text):
        issues.append("Remove AI measurement/status notes from the copy; software reports "
                      "them separately.")
    return issues


_ENDS = re.compile(r"[.!?][\"'’”)\]*_`]*\s*$")


def refuse_edit(current: str, candidate: str, keywords) -> str:
    """Why an edit cannot replace the text it edits, or "". It may cut an unsupported
    claim; it may not add a fact, lose a keyword or come back cut off."""
    from app.services.content import invariants
    if _ENDS.search(current.strip()) and not _ENDS.search(candidate.strip()):
        return "it stops mid-sentence"
    if len(candidate) < len(current) * 0.5:
        return "it cut more than half the text"
    added = [d for d in invariants.diff(current, candidate) if " added: " in d]
    if added:
        return "it added facts not in the draft: " + "; ".join(added[:4])
    before, after = keyword_counts(current, keywords), keyword_counts(candidate, keywords)
    lost = [k for k in keywords or [] if before[k] and not after[k]]
    if lost:
        return "it dropped required keywords: " + ", ".join(lost[:4])
    return ""


