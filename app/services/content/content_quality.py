"""
Content Quality - the "human touch" gate for written content.

Pipeline (polish): grammar fix → AI-likeness score → if too AI-like, humanise →
verify meaning preserved → re-score, bounded loop. So output reads human-written,
not like raw ChatGPT/Claude, WITHOUT changing what it actually says.

Honest notes:
  - Grammar: LanguageTool free API (Grammarly's API is enterprise-only).
  - AI-likeness: a transparent HEURISTIC (sentence-rhythm burstiness + AI-cliché
    density + contraction rate). Real detectors (GPTZero/Originality) are paid and
    unreliable - `ai_score` accepts an injected detector for when a key is added.
  - Meaning guard: embedding cosine similarity - a humanised rewrite that drifts
    from the original's meaning is rejected.
"""

import re
import statistics
import math
import hashlib
from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

_LT_URL = "https://api.languagetool.org/v2/check"
MEANING_MIN_SIM = 0.82   # rewrite must stay this similar to the original
AI_TARGET = 25           # polish until estimated AI-likeness is below this
# The hard ceiling - for the whole piece, AND for every section of a long one. The
# overall number has to meet the target; no single section may read above this, because
# a reader who reaches the one machine-sounding section does not experience an average.
AI_MAXIMUM = 30
MAX_HUMANISE_ROUNDS = 3
# Input cap for a rewrite. This was 8000 - and a 1500-word article is ~11,700 chars, so
# the humaniser was handed two thirds of the draft, rewrote what it saw, and polish()
# stored THAT as the finished piece. ~570 words vanished mid-sentence every time, the
# word-count gate then noticed the piece was short and padded it back with bolted-on
# "Deeper look:" blocks. Grok carries 1M tokens; there was never a reason to cut.
MAX_REWRITE_CHARS = 40000
# A rewrite that comes back this much shorter than its input didn't get rewritten - it
# got truncated. Never adopt it.
REWRITE_MIN_RATIO = 0.85
MIN_HUMANISE_ROUNDS = 1  # ALWAYS humanise at least once - the heuristic under-detects,
                         # so never trust it to skip the de-AI rewrite entirely.

# Phrases that scream "an LLM wrote this".
_AI_TELLS = [
    "in conclusion", "in today's", "in the world of", "in the realm of",
    "it's important to note", "it is important to note", "furthermore", "moreover",
    "delve into", "navigating the", "a testament to", "tapestry", "leverage",
    "seamless", "robust", "ever-evolving", "fast-paced world", "unlock the",
    "elevate your", "when it comes to", "at the end of the day", "game-changer",
    "cutting-edge", "in essence", "ultimately,", "that being said",
]
_SENT_SPLIT = re.compile(r"[.!?]+\s+")
# Possessives are not contractions. The old `\w+'(t|re|s|ll|ve|d|m)` counted "today's",
# "company's" and "the team's" as conversational voice, so the known-AI fixture scored
# 0.20 contractions/sentence - as chatty as real writing. Only genuine 's contractions
# count; every other apostrophe-s is possessive.
_CONTRACTION = re.compile(
    r"\b\w+'(?:t|re|ll|ve|d|m)\b"
    r"|\b(?:it|that|there|here|what|who|he|she|let|how|where|this|nothing|everything)'s\b",
    re.IGNORECASE,
)
_ENDS_SENTENCE = re.compile(r"[.!?][\"')\]]*$")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text or "") if s.strip()]


def _prose_sentences(text: str) -> list[str]:
    """Sentences of actual PROSE - headings, labels and bullets excluded.

    Burstiness is measured across sentence lengths, so structure must not pollute it.
    `_SENT_SPLIT` only breaks on .!? and a heading carries no terminal punctuation, so
    "Who We Serve\n\nWe work with companies that…" was being measured as ONE long
    sentence. On a headed page that manufactured fake long/short variance and a uniform
    corporate draft scored as bursty - i.e. human. Split per line first, then drop any
    line that is a heading/label rather than prose.
    """
    out: list[str] = []
    for raw in (text or "").split("\n"):
        line = raw.strip().lstrip("-*•").strip()
        if not line or line.startswith("#"):
            continue
        # Short and unpunctuated => a heading, label or list item, not a sentence.
        if not _ENDS_SENTENCE.search(line) and len(re.findall(r"\b\w+\b", line)) <= 8:
            continue
        out.extend(s.strip() for s in _SENT_SPLIT.split(line) if s.strip())
    return out


def ai_likeness(text: str) -> int:
    """Heuristic 0-100 (higher = more AI-like). Transparent proxy, not a verdict."""
    words = re.findall(r"\b\w+\b", text or "")
    if len(words) < 30:
        return 0
    sents = _prose_sentences(text) or _sentences(text)
    lengths = [len(re.findall(r"\b\w+\b", s)) for s in sents] or [len(words)]

    # 1) Burstiness: humans vary sentence length; AI is uniform. Low stdev -> AI.
    burst = statistics.pstdev(lengths) if len(lengths) > 1 else 0.0
    burst_score = max(0.0, min(100.0, (8.0 - burst) / 8.0 * 100))

    # 2) AI-cliché density per 100 words.
    low = text.lower()
    hits = sum(low.count(p) for p in _AI_TELLS)
    cliche_score = max(0.0, min(100.0, hits / (len(words) / 100.0) * 30))

    # 3) Contraction rate: formal AI prose rarely contracts.
    contr_per_sent = len(_CONTRACTION.findall(text)) / max(len(sents), 1)
    contr_score = max(0.0, min(100.0, (1.0 - min(contr_per_sent, 1.0)) * 55))

    score = 0.45 * burst_score + 0.35 * cliche_score + 0.20 * contr_score
    return int(round(score))


# Craft signals - a mirror, not a verdict.
#
# These three feed the ai_likeness composite, and that composite is meaningless: it
# grades exactly what `humanize` is prompted to move, so it collapsed to 8/100 on a draft
# ZeroGPT scored 70.5% AI. Reported RAW, though, each one names a specific, fixable thing
# - and unlike the composite they match what you see when you read the piece. Thresholds
# below are measured off real drafts, not guessed:
#   bot-reading drafts : burstiness 4.9-5.9, contractions 0.04-0.05/sentence
#   humanised draft    : burstiness 8.4,     contractions 0.24/sentence
# Burstiness needs length to mean anything (pstdev over 5 sentences is noise), so it is
# only reported once there are enough sentences to measure.
_BURST_MECHANICAL = 6.5
_BURST_VARIED = 8.0
_CONTR_ROBOTIC = 0.10
_CONTR_NATURAL = 0.15
_BURST_MIN_SENTENCES = 12


def craft_signals(text: str) -> dict:
    """What actually makes prose read mechanical, reported without a verdict."""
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
        "contractions_reads": (
            "robotic" if contr < _CONTR_ROBOTIC
            else "natural" if contr >= _CONTR_NATURAL
            else "stiff"
        ),
        "cliche_hits": len(cliches),
        "cliches": cliches[:8],
    }
    if n >= _BURST_MIN_SENTENCES:
        burst = statistics.pstdev(lengths)
        out["burstiness"] = round(burst, 1)
        out["burstiness_reads"] = (
            "mechanical - every sentence the same length" if burst < _BURST_MECHANICAL
            else "varied" if burst >= _BURST_VARIED
            else "flat"
        )
    else:
        out["burstiness"] = None
        out["burstiness_reads"] = "too short to measure"
    return out


class ContentQuality:

    def __init__(self, ai_detector=None):
        # ai_detector: optional callable(text)->0..100 (real GPTZero/ZeroGPT/Originality).
        # When not injected, auto-use the configured real detector (env), if any.
        if ai_detector is None:
            try:
                from app.services.content.ai_detector import get_detector
                ai_detector = get_detector()
            except Exception as e:
                log.warning(f"AI detector init failed, using heuristic: {e}")
                ai_detector = None
        self._detector = ai_detector
        # Whether the LAST ai_score() came from a real detector rather than the proxy.
        self._score_verified = False
        # The LAST ai_score()'s per-section result, when the detector gives one and the
        # copy needed more than one section. None otherwise.
        self._sections: list[dict] | None = None
        self._worst_section: int | None = None
        # Purpose-built humanizer, if one is configured. Our prompt-based rewrite is the
        # fallback - it moves the surface traits our own heuristic grades and little else.
        try:
            from app.services.content.humanizer import get_humanizer
            self._humanizer = get_humanizer()
        except Exception as e:
            log.warning(f"humanizer init failed, using LLM rewrite: {e}")
            self._humanizer = None
        self._humanizer_used = "llm_prompt"

    def _score_source(self) -> str:
        if not self._score_verified:
            return "heuristic"
        try:
            from app.core.config import AI_DETECTOR_PROVIDER
            return AI_DETECTOR_PROVIDER or "detector"
        except Exception:
            return "detector"

    # ── Grammar (LanguageTool, free) ──────────────────────────────────────────

    def grammar_check(self, text: str) -> dict:
        if not text:
            return {"issues": 0, "corrected": text, "samples": []}
        # A single newline reads as ordinary whitespace to the checker, so two separate
        # blocks still ran together and a nav label above a matching heading came back as
        # "Services Services - you repeated a word". A blank line is the boundary it
        # honours. And the send is cut at a word boundary: slicing mid-word handed it
        # "rac" and "icks", which it dutifully reported as the page's spelling mistakes.
        prepared = re.sub(r"\n+", "\n\n", text)[:18000]
        prepared = prepared[:prepared.rfind(" ") or None] if len(prepared) == 18000 else prepared
        try:
            # `auto`, not a pinned language: a page written in Spanish was being checked
            # against English and reported as thousands of misspellings. Let the copy say
            # what it is. (Plain "en" would dodge the dialect question but disables the
            # dictionary altogether - "recieve" and "teh" both come back clean - so the
            # variant question is answered further down instead.)
            res = get_client().post(
                _LT_URL, data={"text": prepared, "language": "auto"}, timeout=15,
            )
            if res.status_code >= 400:
                return {"issues": 0, "corrected": text, "samples": [], "error": f"HTTP {res.status_code}"}
            payload = res.json()
            matches = payload.get("matches", [])
            checked_as = str((payload.get("language") or {}).get("code") or "")
        except Exception as e:
            log.warning(f"grammar check failed: {e}")
            return {"issues": 0, "corrected": text, "samples": []}

        matches = self._to_codepoint_offsets(prepared, matches)
        matches = self._drop_other_variant_spellings(prepared, matches, checked_as)
        # A spelling flag on a word the page uses over and over is the checker meeting the
        # site's own vocabulary, not a mistake: "Zavorik" was reported as a possible
        # spelling error with "Avoid, Favor, Favorite" offered as corrections. Told to fix
        # 364 issues, a founder who opens the list and finds their company name at the top
        # stops trusting the number - so the dictionary comes from the page itself.
        # Against `prepared`, not `text`: every offset the checker returned indexes the
        # string that was sent, and reading them out of the original sliced the wrong
        # characters entirely - "usines", "alytic", "oana" - so nothing matched and nothing
        # was filtered.
        matches = [m for m in matches if not self._is_own_vocabulary(m, prepared)]
        corrected = self._apply(prepared, matches)
        # A count alone cannot be acted on - "89 grammar issues" invites "show me" and has
        # no answer. Each example carries the text the checker objected to, what it said,
        # and its suggested replacement, so the reader can judge it rather than trust it.
        samples = []
        for m in matches[:10]:
            off, ln = m.get("offset"), m.get("length")
            found = prepared[off:off + ln] if isinstance(off, int) and ln else ""
            reps = [r.get("value", "") for r in (m.get("replacements") or [])[:3]]
            ctx = (m.get("context") or {}).get("text") or ""
            samples.append({
                "found": found[:60],
                "message": (m.get("message") or "")[:120],
                "suggestion": ", ".join(r for r in reps if r)[:80],
                "context": ctx[:120],
                "rule": ((m.get("rule") or {}).get("category") or {}).get("name", "")[:40],
            })
        return {"issues": len(matches), "corrected": corrected, "samples": samples}

    @staticmethod
    def _is_spelling_flag(match: dict) -> bool:
        rule = match.get("rule") or {}
        issue = str(rule.get("issueType") or "").lower()
        rule_id = str(rule.get("id") or "").upper()
        return "misspelling" in issue or "SPELL" in rule_id or "TYPO" in rule_id

    @classmethod
    def _drop_other_variant_spellings(cls, text: str, matches: list, checked_as: str) -> list:
        """Drop spelling flags on words that another English spells that way on purpose.

        The checker resolves to one variant and then reports the other as wrong: under
        en-US a site is told "centre" and "colour" are possible spelling mistakes, and under
        en-GB the very same page is told "organization" and "analyze" are. Both readings are
        us asserting a dialect the site never claimed - and it is not a judgement the checker
        can make, because it is not looking at a mistake.

        Decided by evidence rather than by a table of -ise/-ize pairs, which would only ever
        cover the pairs someone thought to write down: the flagged words are simply sent back
        under the other variant, and whatever that dictionary accepts was never misspelt. A
        genuine typo is not in any variant's dictionary, so it survives both passes.
        """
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
                # The other variant's DICTIONARY only. Left to its full rule set it answers
                # a different question and asserts its own preferences right back - en-GB
                # replies that "organisation" should be the Oxford "organization" - which is
                # taste, not a word it failed to find.
                data={"text": "\n\n".join(words), "language": other, "enabledOnly": "true",
                      "enabledRules": f"MORFOLOGIK_RULE_{other.replace('-', '_').upper()}"},
                timeout=15,
            )
            if res.status_code >= 400:
                return matches
            probe = res.json().get("matches", [])
        except Exception as e:  # the other dictionary is unreachable - report what we have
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
        """Re-index the checker's offsets from UTF-16 units into code points.

        LanguageTool is Java, and Java counts a string in UTF-16 code units. Python counts
        code points. The two agree until the page contains one character outside the basic
        plane - an emoji in a heading, a rare CJK glyph - and from that character onward
        every offset it returns is one too high per astral character seen. The samples then
        come back sliced a character late ("uesday" for "Tuesday", "o " for "on ") and the
        proper-noun filter compares characters that are not the flagged word at all, so it
        silences nothing. It reads as a site-specific quirk because only pages carrying such
        a character are affected.
        """
        if not any(ord(c) > 0xFFFF for c in text):
            return matches
        # unit index -> code point index; an astral char owns two units, both pointing at it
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
        """A spelling flag on a name, which a dictionary cannot judge either way.

        A general spellchecker holds common words. People, places, companies and products
        are not in it, so its failing to find one proves nothing: "Sahibzada", "Ajit" and
        "Marinder" were reported as spelling mistakes on a page that names a district, a
        city and a person, with "AIT, Alit, AJI" offered as corrections. Told to fix eight
        issues and finding three of them are the founder's own address, a reader stops
        believing the other five.

        Recognised by position rather than by any list of names: a capitalised word that is
        not opening a sentence is a proper noun in English, whether it appears once or a
        hundred times. Repetition still counts on its own, because a brand can legitimately
        open a sentence. Only spelling rules are silenced - grammar and style flags stand
        however the word is cased.
        """
        rule = (match.get("rule") or {})
        issue = str(rule.get("issueType") or "").lower()
        rule_id = str(rule.get("id") or "").upper()
        if "misspelling" not in issue and "SPELL" not in rule_id and "TYPO" not in rule_id:
            return False
        off, ln = match.get("offset"), match.get("length")
        if not isinstance(off, int) or not ln:
            return False
        word = text[off:off + ln].strip()
        if len(word) < 3 or not word[:1].isupper():
            return False
        if text.count(word) >= 3:
            return True
        # What comes before it: sentence-initial capitals carry no information, mid-sentence
        # ones do. A line break opens a block, so it counts as a sentence start too.
        before = text[:off].rstrip()
        if not before:
            return False
        return before[-1] not in ".!?\n:•-–—"

    @staticmethod
    def _apply(text: str, matches: list) -> str:
        # Apply single-best replacements from the end so offsets stay valid.
        out = text
        for m in sorted(matches, key=lambda x: x.get("offset", 0), reverse=True):
            reps = m.get("replacements") or []
            off, ln = m.get("offset"), m.get("length")
            if reps and off is not None and ln:
                out = out[:off] + reps[0].get("value", out[off:off + ln]) + out[off + ln:]
        return out

    # ── AI-likeness ────────────────────────────────────────────────────────────

    def ai_score(self, text: str) -> int:
        """0..100. Sets `_score_verified` so callers can tell a real detector's verdict
        from the heuristic's guess - they are NOT interchangeable (measured: this
        heuristic scored a draft 8/100 that ZeroGPT scored 70.5% AI)."""
        self._sections = None
        self._worst_section = None
        if self._detector:
            try:
                # A detector that can score in sections is asked for them: long copy is
                # measured whole instead of refused, and the worst section is kept.
                breakdown = getattr(self._detector, "breakdown", None)
                if breakdown is not None:
                    result = breakdown(text)
                    raw = float(result["score"])
                    sections = result.get("sections") or []
                    if len(sections) > 1:
                        self._sections = sections
                        self._worst_section = int(result["worst"])
                else:
                    raw = float(self._detector(text))
                if not math.isfinite(raw) or not 0 <= raw <= 100:
                    raise ValueError("detector score outside 0..100")
                score = int(round(raw))
                self._score_verified = True
                return score
            except Exception as e:
                self._sections = None
                self._worst_section = None
                log.warning(f"ai detector failed, using heuristic: {e}")
        self._score_verified = False
        return ai_likeness(text)

    def _sections_clear(self) -> bool:
        """No section of the last-scored copy is above the hard ceiling. True for copy
        short enough to be scored in one piece - there, the overall score IS the section."""
        worst = getattr(self, "_worst_section", None)
        return worst is None or worst <= AI_MAXIMUM

    def measure_final(self, text: str, *, target: int = AI_TARGET) -> dict:
        """Measure the exact delivered copy; never expose the proxy as a percentage."""
        score = self.ai_score(text)
        verified = self._score_verified
        source = self._score_source()
        worst = getattr(self, "_worst_section", None) if verified else None
        sections = getattr(self, "_sections", None) if verified else None
        clear = self._sections_clear()
        if verified:
            if score <= target and clear:
                state = "target met"
            elif not clear:
                state = (f"one section reads {worst}% AI, above the {AI_MAXIMUM}% maximum; "
                         "needs revision")
            elif score <= AI_MAXIMUM:
                state = f"within {AI_MAXIMUM}% maximum; above {target}% target"
            else:
                state = f"above {AI_MAXIMUM}% maximum; needs revision"
            spread = (f" Scored in {len(sections)} sections; worst section {worst}%."
                      if sections else "")
            note = (f"AI detector estimate: {score}% ({source}; {state}).{spread} "
                    "This is a detector estimate, not a measure of human authorship.")
        else:
            note = (f"AI score: not measured (independent detector unavailable). "
                    f"Target: {target}%, maximum {AI_MAXIMUM}%.")
        return {"ai_score_after": score if verified else None,
                "ai_score_verified": verified, "ai_score_source": source,
                "ai_target": target, "ai_maximum": AI_MAXIMUM,
                "ai_target_met": (score <= target and clear) if verified else None,
                "ai_maximum_met": (score <= AI_MAXIMUM and clear) if verified else None,
                "ai_worst_section": worst,
                "ai_sections": len(sections) if sections else (1 if verified else None),
                "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "user_note": note}

    # ── Humanise (type-aware, meaning-preserving) ─────────────────────────────

    def humanize(self, text: str, content_type: str = "blog") -> str | None:
        """Rewrite `text` to read human. Returns None if the humaniser itself could
        not run, so `polish` can report that the gate did NOT happen instead of
        passing raw AI prose off as humanised."""
        tone = {
            "blog": "engaging and conversational, with a clear point of view and storytelling rhythm",
            "website": "concise, benefit-led and scannable, built to convert",
            "third_party": "authoritative and value-first, matching a neutral expert publication "
                           "(no salesy tone, earn the reader's trust)",
        }.get(content_type, "natural and human")

        # A purpose-built service beats our prompt at this specific job - try it first.
        # Its own "how human is this" score is ignored on purpose: ContentQuality scores
        # the output with the independent detector instead. No vendor grades itself.
        if self._humanizer:
            try:
                out = self._humanizer(text, content_type)
                if out and out.strip() and not self.looks_truncated(text, out):
                    self._humanizer_used = "service"
                    return out.strip()
                log.warning(
                    "humanizer service returned empty or truncated output "
                    f"({len(out or '')} vs {len(text)} chars) - falling back to LLM rewrite",
                )
            except Exception as e:
                log.warning(f"humanizer service failed, falling back to LLM rewrite: {e}")

        self._humanizer_used = "llm_prompt"
        try:
            # Route through the shared provider-aware caller (LLM_PROVIDER + fallback).
            # This used to hardcode get_groq()/llama-3.3-70b: with LLM_PROVIDER=grok and
            # no GROQ_API_KEY, every call raised, the except below swallowed it, and the
            # ENTIRE human-touch gate silently became a no-op that still reported a score.
            # Imported lazily - app.agents.base pulls in the agent runtime, which cycles
            # back to this module at import time.
            from app.agents.base import llm
            resp = llm(
                [
                    {"role": "system", "content":
                        # Written deliberately without dashes. A model imitates the register of
                        # its instructions, so a brief punctuated in em dashes teaches the very
                        # habit this brief is trying to break.
                        "You are an editor improving clarity, usefulness and natural voice. "
                        "Keep the author's meaning and evidence. Do not invent firsthand experience "
                        "or claim to have done the work described.\n"
                        "KEEP THE SHAPE: every heading, list, FAQ and short paragraph stays as it "
                        "is. Never merge a list into prose or join short paragraphs into long "
                        "ones. Long, evenly flowing paragraphs are what reads as machine-written; "
                        "a skimmable page is what people publish.\n"
                        "DO THIS:\n"
                        "1) Make each sentence add a fact, explanation or consequence. Remove repeated "
                        "claims and generic setup. One point per sentence: most under 15 words, "
                        "none over 25.\n"
                        "2) Keep the prose connected and easy to follow. A conjunction or fragment "
                        "is optional, never a requirement. A device used once can be voice; the same device used "
                        "throughout is a signature, and a reader clocks the signature long before "
                        "they clock any single word. Dashes are the usual offender, and this piece "
                        "must not lean on them: use commas, full stops, colons and brackets to do "
                        "that work, and let a dash appear only two or three times in the whole "
                        "piece. Getting burstiness from sentence LENGTH rather than from "
                        "punctuation is the difference between rhythm and a tic.\n"
                        "3) Use contractions only where natural for the audience. Do not insert them "
                        "to meet a quota or turn clear sentences into choppy fragments.\n"
                        "4) Sound like a practitioner, not a vendor: take a position, name a trade-off, "
                        "explain a trade-off or answer an objection only if the draft supports it. "
                        "Do not manufacture an aside, question or contrarian opinion.\n"
                        "5) Sharpen vague claims using ONLY facts already present in the draft. Never add "
                        "a number, client, result, price or date that is not already there. 'Improves "
                        "rankings' is bot copy, but inventing '43% in 90 days' to fix it is far worse "
                        "than leaving it vague: it becomes a fabricated claim the client publishes as "
                        "their own. Kill vagueness through direct LANGUAGE, never through invented data.\n"
                        "6) Cut the vocabulary that signals register without carrying meaning. The "
                        "test is deletion: if a word or phrase can be removed and the sentence "
                        "loses nothing but a bit of polish, it was there to sound a certain way, "
                        "not to say something, and that is what reads as machine-written. It shows "
                        "up as connectives that announce a turn the sentence already makes, "
                        "intensifiers that upgrade a claim without evidence, and abstract nouns "
                        "standing where a concrete one belongs. Judge every phrase this way rather "
                        "than hunting for particular words: the moment you work from a list of "
                        "banned terms you write around the list and keep the register.\n"
                        "7) Kill filler, hedging and throat-clearing. Never open a section by restating its "
                        "heading. Paragraphs run one to three sentences.\n"
                        "HARD CONSTRAINTS: Do NOT change facts, numbers, claims or the core message, "
                        "and do NOT invent facts about the client (no fake stats, clients or case studies). "
                        "Every name of a company, product or person is reproduced EXACTLY as it appears "
                        "in the draft, character for character. Do not re-spell one from memory or from "
                        "how it sounds; a misspelt client name makes the whole piece unusable. "
                        "Keep all headings/structure and keep roughly the same length or longer, never cut "
                        "it down. Output ONLY the rewritten text, nothing else."},
                    {"role": "user", "content":
                        f"Edit this in a {tone} voice for a reader who wants useful, clear writing. "
                        f"Keep the meaning exact. Return the piece IN FULL, every "
                        f"section through to the final sentence:\n\n{text[:MAX_REWRITE_CHARS]}"},
                ],
                None,             # no tools
                0.92,             # temperature - high, we want varied rhythm
                8000,             # max_tokens - a 1500-word rewrite needs ~2.5k, plus headroom
                # Rewriting is transformation, not deliberation, and on gpt-oss the
                # thinking is charged to the same budget as the answer. Left to itself it
                # spent that budget reasoning about a copy-edit and returned a draft with
                # its tail missing.
                reasoning_effort="low",
            )
            out = (resp.choices[0].message.content or "").strip()
            if not out:
                log.error("humanize: provider returned empty text - human-touch gate did not run")
                return None
            if self.looks_truncated(text, out):
                log.error(
                    f"humanize: rewrite came back truncated ({len(out)} vs {len(text)} chars) - "
                    "discarding it. Better un-humanised and whole than humanised and amputated.",
                )
                return None
            return out
        except Exception as e:
            # Loud, not silent: this is the whole human-touch gate failing.
            log.error(f"humanize FAILED - content ships un-humanised: {e}")
            return None

    # ── Completeness guard ─────────────────────────────────────────────────────

    @staticmethod
    def looks_truncated(original: str, rewrite: str) -> bool:
        """True when a rewrite lost the end of the document rather than rewriting it.

        Sibling of `meaning_preserved`: that one catches a rewrite that says something
        else, this one catches a rewrite that stops saying anything. Any transform can
        drop the tail - an input cap, a max_tokens ceiling, a dropped stream - and every
        one of them looks like a normal successful response. The only tell is the shape
        of what came back.
        """
        if not rewrite:
            return True
        if len(rewrite) < len(original or "") * REWRITE_MIN_RATIO:
            return True
        # Prose that stops mid-sentence was cut off, not finished. Closing quotes,
        # brackets and markdown may follow the stop: an article ending on an italic
        # call to action ("...on track.*") read as cut off, and a whole humanised
        # rewrite at 94% of the original's length was thrown away for it.
        return not re.search(r"[.!?][\"'’”)\]*_`]*\s*$", rewrite.strip())

    # ── Meaning guard ──────────────────────────────────────────────────────────

    @staticmethod
    def meaning_preserved(original: str, rewrite: str) -> bool:
        try:
            from app.core.embedding_client import embed_text
            a, b = embed_text(original[:4000]), embed_text(rewrite[:4000])
            if not a or not b:
                return True  # can't verify → don't block
            dot = sum(x * y for x, y in zip(a, b))
            na = sum(x * x for x in a) ** 0.5
            nb = sum(y * y for y in b) ** 0.5
            sim = dot / (na * nb) if na and nb else 1.0
            return sim >= MEANING_MIN_SIM
        except Exception:
            return True

    # ── Polish (the full gate) ─────────────────────────────────────────────────

    def polish(self, text: str, content_type: str = "blog", *, target: int = AI_TARGET) -> dict:
        gram = self.grammar_check(text)
        current = gram.get("corrected") or text
        ai_before = self.ai_score(current)
        rounds = 0
        error: str | None = None
        # ALWAYS humanise at least MIN_HUMANISE_ROUNDS - the heuristic under-detects
        # real AI text, so we must not let a low score skip the de-AI rewrite. Keep
        # going while still too AI-like, up to MAX rounds.
        best, best_score = current, ai_before
        best_verified = self._score_verified
        best_worst, best_sections = self._worst_section, self._sections

        def rank(score: int, worst: int | None) -> tuple:
            # A section over the ceiling outranks the overall number: a rewrite that
            # clears the one machine-sounding section is better even if the average
            # barely moved. For copy scored in one piece this is just the score.
            return (max(0, (worst or 0) - AI_MAXIMUM), score)

        def still_failing() -> bool:
            return best_score > target or (best_worst is not None and best_worst > AI_MAXIMUM)

        while (rounds < MIN_HUMANISE_ROUNDS or still_failing()) and rounds < MAX_HUMANISE_ROUNDS:
            rewrite = self.humanize(best, content_type)
            if rewrite is None:
                # The humaniser could not run at all (provider down / no key). The gate
                # did NOT happen - record it rather than reporting a pass on raw AI text.
                error = "humaniser_unavailable"
                break
            if rewrite == best or not self.meaning_preserved(text, rewrite):
                break  # drifted or no change → keep what we have
            rounds += 1
            score = self.ai_score(rewrite)
            worst, sections = self._worst_section, self._sections
            # A failed detector's proxy cannot beat a measured result. Keep the
            # provenance with the selected draft, not the last attempted rewrite.
            verified = self._score_verified
            if best_verified and not verified:
                error = "detector_unavailable"
                break
            if best_verified and verified and rank(score, worst) >= rank(best_score, best_worst):
                break
            if rounds == 1:
                # Always take the first rewrite: the heuristic under-detects, so a
                # "already low" score on raw AI prose must not veto the de-AI pass.
                best, best_score = rewrite, score
                best_verified = verified
                best_worst, best_sections = worst, sections
            elif (verified and not best_verified) or rank(score, worst) < rank(best_score, best_worst):
                best, best_score = rewrite, score
                best_verified = verified
                best_worst, best_sections = worst, sections
            else:
                # A later round came back worse - keep the better draft rather than
                # blindly adopting the last one, which is what this used to do.
                break
        current, ai_now = best, best_score
        verified = best_verified
        self._score_verified = verified
        # The sections belong to the draft that was kept, not to the last one scored.
        self._worst_section = best_worst if verified else None
        self._sections = best_sections if verified else None
        source = self._score_source()
        # A pass means the gate ran AND a REAL detector says the result is clean.
        #
        # The heuristic cannot certify anything. It scores exactly three things -
        # burstiness, a fixed cliché list, contraction rate - and `humanize` is a prompt
        # that optimises exactly those three. So the humaniser games the scoreboard: a
        # draft scored 8/100 here came back 70.5% AI from ZeroGPT. Reporting that 8 as a
        # pass is how AI copy ships with a clean bill of health. Without a real detector
        # the honest answer is "unverified", never "passed".
        passed = (ai_now <= target and rounds > 0 and error is None and verified
                  and self._sections_clear())
        if error:
            log.error(f"content quality: {error} - quality gate incomplete for {len(text)} chars")
        elif not verified:
            log.warning(
                "content quality: scored by HEURISTIC only (no AI_DETECTOR_PROVIDER) - "
                f"score {ai_now} is an unverified proxy, not a pass",
            )
        return {
            "final": current,
            "content_type": content_type,
            "grammar_issues_fixed": gram.get("issues", 0),
            "ai_score_before": ai_before,
            "ai_score_after": ai_now,
            "ai_score_source": source,
            "ai_score_verified": verified,
            "ai_worst_section": self._worst_section,
            "ai_sections": len(self._sections) if self._sections else (1 if verified else None),
            # The honest half of the report: raw, specific, and free - no API needed.
            "craft": craft_signals(current),
            "humaniser": self._humanizer_used,
            "humanise_rounds": rounds,
            "error": error,
            "passed": passed,
        }
