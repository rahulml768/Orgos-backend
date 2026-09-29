"""
Content measurements: grammar (LanguageTool) and AI-likeness (a real detector, or the
heuristic marked unverified), plus craft signals. No rewriting happens here - the writers'
quality gate (ContentBaseAgent._quality_gate) uses these to check copy.

A check that could not run is reported as not verified, never as clean. Decision
history: docs/content-quality-gate.md.
"""

from __future__ import annotations

import hashlib
import math
import re
import statistics
from dataclasses import dataclass

from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

_LT_URL = "https://api.languagetool.org/v2/check"
#: LanguageTool's free API refuses requests over 20,000 characters, and an 11,000-char
#: request timed out; smaller chunks answer inside the timeout. A chunk grows by at most
#: one character per line when its single newlines are doubled for the request.
_LT_CHUNK_CHARS = 8000
_LT_TIMEOUT = 25
_LT_ATTEMPTS = 2


AI_TARGET = 25           # AI-likeness at or below this meets the target
AI_MAXIMUM = 30          # ceiling for the whole piece and for every scored section


# Phrases that scream "an LLM wrote this".
_AI_TELLS = [
    "in conclusion", "in today's", "in the world of", "in the realm of",
    "it's important to note", "it is important to note", "furthermore", "moreover",
    "delve into", "navigating the", "a testament to", "tapestry", "leverage",
    "seamless", "robust", "ever-evolving", "fast-paced world", "unlock the",
    "elevate your", "when it comes to", "at the end of the day", "game-changer",
    "cutting-edge", "in essence", "ultimately,", "that being said",
]
# Genuine contractions only: "today's" and "the team's" are possessives, not voice.
_CONTRACTION = re.compile(
    r"\b\w+['’](?:t|re|ll|ve|d|m)\b"
    r"|\b(?:it|that|there|here|what|who|he|she|let|how|where|this|nothing|everything)['’]s\b",
    re.IGNORECASE,
)
_ENDS_SENTENCE = re.compile(r"[.!?][\"'’”)\]]*$")
_LIST_ITEM = re.compile(r"^(?:[-*+•]|\d+[.)])\s+")
_ABBREVIATIONS = {"e.g", "i.e", "etc", "vs", "mr", "mrs", "ms", "dr", "st", "no", "inc",
                  "ltd", "co", "jr", "sr", "approx", "a.m", "p.m", "u.s", "u.k", "fig"}


# ── Heuristic (indicative only) ────────────────────────────────────────────────


def _split_sentences(text: str) -> list[str]:
    """Split on terminal punctuation, but not after an abbreviation or an initial."""
    out: list[str] = []
    for piece in re.split(r"(?<=[.!?])\s+", (text or "").strip()):
        m = re.search(r"([\w.]+)\.$", out[-1]) if out else None
        if m and (m.group(1).lower() in _ABBREVIATIONS or re.fullmatch(r"[A-Za-z]", m.group(1))):
            out[-1] = f"{out[-1]} {piece}"
        elif piece.strip():
            out.append(piece.strip())
    return out


def _sentences(text: str) -> list[str]:
    return _split_sentences(text)


def _prose_sentences(text: str) -> list[str]:
    """Sentences of prose only: headings, short unpunctuated labels and list items are
    excluded, so page structure does not pass for sentence-length variation."""
    out: list[str] = []
    for raw in (text or "").split("\n"):
        line = raw.strip()
        if not line or line.startswith("#") or _LIST_ITEM.match(line):
            continue
        if not _ENDS_SENTENCE.search(line) and len(re.findall(r"\b\w+\b", line)) <= 8:
            continue
        out.extend(_split_sentences(line))
    return out


def ai_likeness(text: str) -> int:
    """Heuristic 0-100 (higher = more AI-like). A transparent proxy that a humaniser can
    game - it never certifies anything (see ContentQuality.score)."""
    words = re.findall(r"\b\w+\b", text or "")
    if len(words) < 30:
        return 0
    sents = _prose_sentences(text) or _sentences(text)
    lengths = [len(re.findall(r"\b\w+\b", s)) for s in sents] or [len(words)]
    burst = statistics.pstdev(lengths) if len(lengths) > 1 else 0.0
    burst_score = max(0.0, min(100.0, (8.0 - burst) / 8.0 * 100))
    low = text.lower()
    hits = sum(low.count(p) for p in _AI_TELLS)
    cliche_score = max(0.0, min(100.0, hits / (len(words) / 100.0) * 30))
    contr_per_sent = len(_CONTRACTION.findall(text)) / max(len(sents), 1)
    contr_score = max(0.0, min(100.0, (1.0 - min(contr_per_sent, 1.0)) * 55))
    return int(round(0.45 * burst_score + 0.35 * cliche_score + 0.20 * contr_score))


# Craft signals: reported raw, as things to fix, never as a verdict. Thresholds come from
# a handful of measured drafts and are indicative, not authoritative.
_BURST_MECHANICAL = 6.5
_BURST_VARIED = 8.0
_CONTR_ROBOTIC = 0.10
_CONTR_NATURAL = 0.15
_BURST_MIN_SENTENCES = 12


def craft_signals(text: str) -> dict:
    """What makes prose read mechanical, reported without a verdict."""
    sents = _prose_sentences(text or "")
    n = len(sents)
    if not n:
        return {}
    lengths = [len(re.findall(r"\b\w+\b", s)) for s in sents]
    contr = len(_CONTRACTION.findall(text or "")) / n
    low = (text or "").lower()
    cliches = sorted({p for p in _AI_TELLS if p in low})
    out: dict = {
        "sentences": n,
        "contractions_per_sentence": round(contr, 2),
        "contractions_reads": ("robotic" if contr < _CONTR_ROBOTIC
                               else "natural" if contr >= _CONTR_NATURAL else "stiff"),
        "cliche_hits": len(cliches),
        "cliches": cliches[:8],
    }
    if n >= _BURST_MIN_SENTENCES:
        burst = statistics.pstdev(lengths)
        out["burstiness"] = round(burst, 1)
        out["burstiness_reads"] = ("mechanical - every sentence the same length"
                                   if burst < _BURST_MECHANICAL
                                   else "varied" if burst >= _BURST_VARIED else "flat")
    else:
        out["burstiness"] = None
        out["burstiness_reads"] = "too short to measure"
    return out


# ── Results ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AiScore:
    """One scoring of one text. Returned, never stored on the service."""
    score: int
    verified: bool                  # a real detector, not the heuristic
    source: str
    sections: tuple = ()            # per-section results when scored in more than one
    worst: int | None = None

    @property
    def sections_clear(self) -> bool:
        return self.worst is None or self.worst <= AI_MAXIMUM

    def rank(self) -> tuple:
        # A section over the ceiling outranks the average.
        return (max(0, (self.worst or 0) - AI_MAXIMUM), self.score)


def _source_label(verified: bool) -> str:
    if not verified:
        return "heuristic"
    from app.core.config import AI_DETECTOR_PROVIDER
    return AI_DETECTOR_PROVIDER or "detector"


# ── Text chunking ──────────────────────────────────────────────────────────────


def _cut(text: str, start: int, limit: int, seps: tuple[str, ...]) -> int:
    """End of a chunk starting at `start`: the last separator before the limit, else
    the limit itself. A heading separator cuts before the heading, others after."""
    end = start + limit
    if end >= len(text):
        return len(text)
    for sep in seps:
        at = text.rfind(sep, start + 1, end)
        if at > start:
            return at + 1 if sep.startswith("\n#") else at + len(sep)
    return end


def _spans(text: str, limit: int, seps: tuple[str, ...]) -> list[tuple[int, int]]:
    spans, start = [], 0
    while start < len(text):
        end = _cut(text, start, limit, seps)
        spans.append((start, end))
        start = end
    return spans


def _request_view(chunk: str) -> tuple[str, list[int]]:
    """The chunk as sent to the checker, with the index in `chunk` of every character.

    A single newline reads as a space to LanguageTool, so separate lines ran together
    ("Services Services - you repeated a word"); each single newline goes over the wire
    as a blank line. Only the request changes - the document is never rebuilt from it."""
    parts, origin = [], []
    for m in re.finditer(r"\n+|[^\n]+", chunk):
        piece = m.group(0)
        if piece == "\n":
            parts.append("\n\n")
            origin += [m.start(), m.start()]
        else:
            parts.append(piece)
            origin += range(m.start(), m.end())
    origin.append(len(chunk))
    return "".join(parts), origin


# ── The gate ───────────────────────────────────────────────────────────────────


class ContentQuality:
    """Stateless apart from its configuration: every result is returned, so one instance
    can serve concurrent requests."""

    def __init__(self, ai_detector=None):
        # ai_detector: callable(text)->0..100, optionally with `.breakdown`. When not
        # injected, the configured real detector (env), if any.
        if ai_detector is None:
            try:
                from app.services.content.ai_detector import get_detector
                ai_detector = get_detector()
            except Exception as e:
                log.warning(f"AI detector init failed, using heuristic: {e}")
        self._detector = ai_detector

    # ── Grammar (LanguageTool, free) ──────────────────────────────────────────

    def grammar_check(self, text: str) -> dict:
        """Check `text` in chunks; corrections go onto the original text by offset, so
        its length and formatting survive. status: verified | partial | failed."""
        if not text or not text.strip():
            return {"status": "verified", "issues": 0, "corrected": text, "samples": []}
        spans = _spans(text, _LT_CHUNK_CHARS, ("\n\n", "\n", " "))
        matches: list[dict] = []
        by_language: dict[str, list[dict]] = {}
        failed, error = 0, ""
        for start, end in spans:
            request, origin = _request_view(text[start:end])
            payload = self._check_chunk(request)
            if isinstance(payload, str):
                failed, error = failed + 1, payload
                log.warning(f"grammar check failed for chars {start}-{end}: {payload}")
                continue
            language = str((payload.get("language") or {}).get("code") or "")
            for m in self._to_codepoint_offsets(request, payload.get("matches", [])):
                mapped = self._to_original(m, origin, start)
                if mapped is not None:
                    matches.append(mapped)
                    by_language.setdefault(language, []).append(mapped)

        if failed == len(spans):
            return {"status": "failed", "issues": None, "corrected": text, "samples": [],
                    "error": error or "grammar check failed", "chunks": len(spans)}
        matches = [m for language, group in by_language.items()
                   for m in self._drop_other_variant_spellings(text, group, language)]
        matches = [m for m in matches if not self._is_own_vocabulary(m, text)]
        matches.sort(key=lambda m: m["offset"])
        # A dictionary's first guess replaces any word it does not know: "gumline" became
        # "gumlike" in a dental article. The writer is a model, and models do not mistype;
        # they use trade words. Spelling flags are reported, never applied.
        fixes = [m for m in matches if not self._is_spelling_flag(m)]
        samples = []
        for m in matches[:10]:
            reps = [r.get("value", "") for r in (m.get("replacements") or [])[:3]]
            samples.append({
                "found": text[m["offset"]:m["offset"] + m["length"]][:60],
                "message": (m.get("message") or "")[:120],
                "suggestion": ", ".join(r for r in reps if r)[:80],
                "context": ((m.get("context") or {}).get("text") or "")[:120],
                "rule": ((m.get("rule") or {}).get("category") or {}).get("name", "")[:40],
            })
        out = {"status": "partial" if failed else "verified", "issues": len(matches),
               "fixed": len(fixes), "corrected": self._apply(text, fixes), "samples": samples,
               "spelling_flags": [text[m["offset"]:m["offset"] + m["length"]]
                                  for m in matches if m not in fixes][:20],
               "chunks": len(spans)}
        if failed:
            out.update(chunks_failed=failed, error=error)
        return out

    @staticmethod
    def _check_chunk(request: str) -> dict | str:
        """LanguageTool's answer for one request, or the error as a string. Retried once:
        the free API times out and rate-limits intermittently."""
        error = ""
        for _ in range(_LT_ATTEMPTS):
            try:
                # `auto`: a Spanish page checked as English came back as thousands of
                # misspellings. The dialect is settled afterwards, by evidence.
                res = get_client().post(_LT_URL, data={"text": request, "language": "auto"},
                                        timeout=_LT_TIMEOUT)
                if res.status_code < 400:
                    return res.json()
                error = f"HTTP {res.status_code}"
                if res.status_code < 429:
                    break               # a request the API will never accept
            except Exception as e:
                error = str(e)[:200] or type(e).__name__
        return error

    @staticmethod
    def _to_original(match: dict, origin: list[int], base: int) -> dict | None:
        """A match re-indexed from the request text onto the original document."""
        off, ln = match.get("offset"), match.get("length")
        if not isinstance(off, int) or not isinstance(ln, int) or off < 0 \
                or off + ln >= len(origin):
            return None
        start = origin[off]
        end = origin[off + ln - 1] + 1 if ln else start
        return dict(match, offset=base + start, length=max(end - start, 0))

    @staticmethod
    def _is_spelling_flag(match: dict) -> bool:
        rule = match.get("rule") or {}
        issue = str(rule.get("issueType") or "").lower()
        rule_id = str(rule.get("id") or "").upper()
        return "misspelling" in issue or "SPELL" in rule_id or "TYPO" in rule_id

    @classmethod
    def _drop_other_variant_spellings(cls, text: str, matches: list, checked_as: str) -> list:
        """Drop spelling flags on words another English spells that way on purpose
        ("colour" under en-US, "organization" under en-GB): the flagged words are sent
        to the other variant's dictionary, and what it accepts was never misspelt."""
        if not matches or not checked_as.lower().startswith("en"):
            return matches
        other = "en-GB" if checked_as.lower() != "en-gb" else "en-US"
        words: dict[str, str] = {}
        for m in matches:
            off, ln = m.get("offset"), m.get("length")
            if cls._is_spelling_flag(m) and isinstance(off, int) and ln:
                w = text[off:off + ln].strip()
                if w:
                    words[w] = w
        if not words:
            return matches
        try:
            res = get_client().post(
                _LT_URL,
                # Dictionary only: the full rule set answers a different question.
                data={"text": "\n\n".join(words), "language": other, "enabledOnly": "true",
                      "enabledRules": f"MORFOLOGIK_RULE_{other.replace('-', '_').upper()}"},
                timeout=15,
            )
            if res.status_code >= 400:
                return matches
            probe = res.json().get("matches", [])
        except Exception as e:
            log.warning(f"variant probe failed: {e}")
            return matches
        joined = "\n\n".join(words)
        probe = cls._to_codepoint_offsets(joined, probe)
        still_wrong = {
            joined[m["offset"]:m["offset"] + m["length"]].strip()
            for m in probe
            if cls._is_spelling_flag(m) and isinstance(m.get("offset"), int) and m.get("length")
        }
        return [
            m for m in matches
            if not cls._is_spelling_flag(m)
            or text[m.get("offset", 0):m.get("offset", 0) + (m.get("length") or 0)].strip() in still_wrong
        ]

    @staticmethod
    def _to_codepoint_offsets(text: str, matches: list) -> list:
        """LanguageTool (Java) counts UTF-16 units; Python counts code points. They differ
        after any character outside the basic plane, e.g. an emoji."""
        if not any(ord(c) > 0xFFFF for c in text):
            return matches
        units: list[int] = []
        for i, ch in enumerate(text):
            units.append(i)
            if ord(ch) > 0xFFFF:
                units.append(i)
        units.append(len(text))
        last = len(units) - 1
        out = []
        for m in matches:
            off, ln = m.get("offset"), m.get("length")
            if isinstance(off, int) and isinstance(ln, int) and 0 <= off <= last:
                start = units[off]
                end = units[min(off + ln, last)]
                m = dict(m, offset=start, length=max(end - start, 0))
            out.append(m)
        return out

    @staticmethod
    def _is_own_vocabulary(match: dict, text: str) -> bool:
        """A spelling flag on a name, which a dictionary cannot judge: a capitalised word
        mid-sentence, or one the page repeats. Grammar and style flags always stand."""
        if not ContentQuality._is_spelling_flag(match):
            return False
        off, ln = match.get("offset"), match.get("length")
        if not isinstance(off, int) or not ln:
            return False
        word = text[off:off + ln].strip()
        if len(word) < 3 or not word[:1].isupper():
            return False
        if text.count(word) >= 3:
            return True
        before = text[:off].rstrip()
        if not before:
            return False
        return before[-1] not in ".!?\n:•-–—"

    _MARKUP = set("*#|`_[]>")

    @classmethod
    def _apply(cls, text: str, matches: list) -> str:
        """First suggestion of each match, applied from the end. Never an edit that
        overlaps another, moves a line break or changes markdown characters."""
        out, floor = text, len(text) + 1
        for m in sorted(matches, key=lambda x: x.get("offset", 0), reverse=True):
            reps = m.get("replacements") or []
            off, ln = m.get("offset"), m.get("length")
            if not reps or not isinstance(off, int) or not ln or off + ln > floor:
                continue
            span, rep = out[off:off + ln], reps[0].get("value")
            if rep is None or "\n" in span or "\n" in rep:
                continue
            if [c for c in span if c in cls._MARKUP] != [c for c in rep if c in cls._MARKUP]:
                continue
            out, floor = out[:off] + rep + out[off + ln:], off
        return out

    # ── AI-likeness ────────────────────────────────────────────────────────────

    def score(self, text: str) -> AiScore:
        """Score with the real detector when there is one; the heuristic otherwise, and
        then marked unverified. Long copy scored in sections keeps its worst section."""
        if self._detector:
            try:
                breakdown = getattr(self._detector, "breakdown", None)
                sections, worst = (), None
                if breakdown is not None:
                    result = breakdown(text)
                    raw = float(result["score"])
                    if len(result.get("sections") or []) > 1:
                        sections = tuple(result["sections"])
                        worst = int(result["worst"])
                else:
                    raw = float(self._detector(text))
                if not math.isfinite(raw) or not 0 <= raw <= 100:
                    raise ValueError("detector score outside 0..100")
                return AiScore(int(round(raw)), True, _source_label(True), sections, worst)
            except Exception as e:
                log.warning(f"ai detector failed, using heuristic: {e}")
        return AiScore(ai_likeness(text), False, _source_label(False))

    def ai_score(self, text: str) -> int:
        """The number alone. Use `score` when you need to know where it came from."""
        return self.score(text).score

    def measure_final(self, text: str, *, target: int = AI_TARGET) -> dict:
        """Measure the exact delivered copy; never expose the proxy as a percentage."""
        s = self.score(text)
        if s.verified:
            if s.score <= target and s.sections_clear:
                # About AI-likeness only - never read as the copy being good.
                state = "AI-likeness target met"
            elif not s.sections_clear:
                state = (f"one section reads {s.worst}% AI, above the {AI_MAXIMUM}% maximum; "
                         "needs revision")
            elif s.score <= AI_MAXIMUM:
                state = f"within {AI_MAXIMUM}% maximum; above {target}% target"
            else:
                state = f"above {AI_MAXIMUM}% maximum; needs revision"
            spread = (f" Scored in {len(s.sections)} sections; worst section {s.worst}%."
                      if s.sections else "")
            note = (f"AI detector estimate: {s.score}% ({s.source}; {state}).{spread} "
                    "This is a detector estimate, not a measure of human authorship.")
        else:
            note = (f"AI score: not measured (independent detector unavailable). "
                    f"Target: {target}%, maximum {AI_MAXIMUM}%.")
        return {"ai_score_after": s.score if s.verified else None,
                "ai_score_verified": s.verified, "ai_score_source": s.source,
                "ai_target": target, "ai_maximum": AI_MAXIMUM,
                "ai_target_met": (s.score <= target and s.sections_clear) if s.verified else None,
                "ai_maximum_met": (s.score <= AI_MAXIMUM and s.sections_clear) if s.verified else None,
                "ai_worst_section": s.worst if s.verified else None,
                "ai_sections": len(s.sections) if s.sections else (1 if s.verified else None),
                "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "user_note": note}

    # ── Humanise ───────────────────────────────────────────────────────────────


    # ── Meaning ────────────────────────────────────────────────────────────────


    # ── Polish (the full gate) ─────────────────────────────────────────────────

