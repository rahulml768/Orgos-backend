"""
Real AI-content detector.

Replaces the transparent heuristic in ContentQuality with a genuine detector
(GPTZero / Sapling / Originality.ai) when AI_DETECTOR_PROVIDER + AI_DETECTOR_API_KEY
are set. Returns a 0..100 "AI-likeness" score so the humanise gate can fire on a
real signal instead of a proxy.

All providers normalise to: 0 = definitely human, 100 = definitely AI.
Network/parse failures raise - ContentQuality catches and falls back to heuristic.

LONG COPY IS SCORED IN SECTIONS. Every detector caps what one request may carry, and
the first version of this refused anything over the cap - so a 2,000-word article, the
exact piece where AI-sounding prose costs the most, came back "not measured" while the
subscription was still being paid for. Now the copy is cut at paragraph boundaries into
sections that fit, each is scored, and two numbers come back: the length-weighted
average (the overall estimate, comparable to a single scan) and the worst section. The
worst one is kept on purpose. One section reading 85% AI inside nine clean ones averages
out to something that looks borderline, and a reader who reaches that section does not
experience an average.
"""

import functools
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor

from app.core.config import AI_DETECTOR_PROVIDER, AI_DETECTOR_API_KEY
from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

# Detector APIs cap input size; keep requests bounded and cheap. A section never
# reaches this - see SECTION_CHARS - it is the last line of defence in each provider.
_MAX_CHARS = 12000

#: Largest section sent in one request. Under every provider's known cap (GPTZero
#: scans 10,000 characters, Sapling's web tier 2,000 but its API more), so switching
#: providers never starts failing on length. About 1,300 words: still a real section of
#: an article, not a sentence the detector has to guess about.
SECTION_CHARS = int(os.getenv("AI_DETECTOR_SECTION_CHARS", "8000") or 8000)

#: Detectors are unreliable on short text - a paragraph on its own can score anything.
#: A trailing piece smaller than this is folded into the section before it.
MIN_SECTION_CHARS = 1200

#: A document needing more sections than this is not scored at all rather than scored
#: in part: a verdict on the first twelve sections is not a verdict on the document,
#: and reporting it as one is how an unread ending ships with a clean bill of health.
MAX_SECTIONS = 12

_PARAGRAPH_SPLIT = re.compile(r"\n\s*\n")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def _percentage(value, *, probability: bool = False) -> int:
    if value is None or isinstance(value, bool):
        raise ValueError("detector response has no numeric score")
    number = float(value)
    maximum = 1 if probability else 100
    if not math.isfinite(number) or not 0 <= number <= maximum:
        raise ValueError("detector score out of range")
    return int(round(number * 100 if probability else number))


def _gptzero(text: str) -> int:
    """https://api.gptzero.me - returns completely_generated_prob 0..1."""
    res = get_client().post(
        "https://api.gptzero.me/v2/predict/text",
        headers={"x-api-key": AI_DETECTOR_API_KEY, "Content-Type": "application/json"},
        json={"document": text[:_MAX_CHARS]},
        timeout=30,
    )
    res.raise_for_status()
    data = res.json()
    doc = (data.get("documents") or [{}])[0]
    prob = doc.get("completely_generated_prob")
    if prob is None:
        prob = (doc.get("class_probabilities") or {}).get("ai")
    return _percentage(prob, probability=True)


def _sapling(text: str) -> int:
    """https://sapling.ai - returns score 0..1 (probability AI-generated)."""
    res = get_client().post(
        "https://api.sapling.ai/api/v1/aidetect",
        json={"key": AI_DETECTOR_API_KEY, "text": text[:_MAX_CHARS]},
        timeout=30,
    )
    res.raise_for_status()
    return _percentage(res.json().get("score"), probability=True)


def _originality(text: str) -> int:
    """https://originality.ai - scores.ai is 0..1 probability AI."""
    res = get_client().post(
        "https://api.originality.ai/api/v1/scan/ai",
        headers={"X-OAI-API-KEY": AI_DETECTOR_API_KEY, "Content-Type": "application/json"},
        json={"content": text[:_MAX_CHARS]},
        timeout=30,
    )
    res.raise_for_status()
    return _percentage((res.json().get("score") or {}).get("ai"), probability=True)


#: Which ZeroGPT API the key is for: "direct" - the Business API behind a zerogpt.com
#: account (header ApiKey) - or "rapidapi", the reseller.
ZEROGPT_API = (os.getenv("AI_DETECTOR_ZEROGPT_API", "direct") or "direct").strip().lower()


@functools.lru_cache(maxsize=64)
def _zerogpt_data(text: str) -> dict:
    """ZeroGPT's answer for one section, kept so the score and the flagged sentences come
    from one paid request. A failure raises and is not cached.

    Both APIs are read into one shape: is_gpt_generated (0..100) and
    gpt_generated_sentences (the lines it highlights). The Business API answers 200 with
    success false when the account is out of API credits - that is a failure, not a 0."""
    if ZEROGPT_API != "rapidapi":
        res = get_client().post(
            "https://api.zerogpt.com/api/detect/detectText",
            headers={"ApiKey": AI_DETECTOR_API_KEY or "", "Content-Type": "application/json"},
            json={"input_text": text[:_MAX_CHARS]},
            timeout=30,
        )
        res.raise_for_status()
        body = res.json() or {}
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        if not body.get("success") or data.get("fakePercentage") is None:
            raise RuntimeError(f"zerogpt: {body.get('message') or 'no fakePercentage in response'}")
        return {"is_gpt_generated": data["fakePercentage"],
                "gpt_generated_sentences": data.get("h") or []}
    res = get_client().post(
        "https://zerogpt.p.rapidapi.com/api/v1/detectText",
        headers={
            "Content-Type": "application/json",
            "X-RapidAPI-Key": AI_DETECTOR_API_KEY,
            "X-RapidAPI-Host": "zerogpt.p.rapidapi.com",
        },
        json={"input_text": text[:_MAX_CHARS]},
        timeout=30,
    )
    res.raise_for_status()
    return (res.json() or {}).get("data") or {}


def _zerogpt(text: str) -> int:
    """ZeroGPT - is_gpt_generated is already 0..100.

    Worth having even though the others exist: it's the detector people actually paste
    their copy into to check us, and a gate is only useful if it optimises against the
    scoreboard that will judge the work. Set AI_DETECTOR_API_KEY to the zerogpt.com
    account's API key (or a RapidAPI key with AI_DETECTOR_ZEROGPT_API=rapidapi).
    """
    data = _zerogpt_data(text)
    score = data.get("is_gpt_generated")
    if score is None:
        # Some responses only carry the human side; derive rather than assume 0 (a
        # silent 0 would read as "certified human" and wave AI copy straight through).
        human = data.get("is_human_written")
        if human is None:
            raise RuntimeError("zerogpt: no is_gpt_generated / is_human_written in response")
        score = 100.0 - float(human)
    return _percentage(score)


def flagged_sentences(text: str) -> list[str]:
    """The sentences the detector highlights, for detectors that say which (ZeroGPT);
    [] for the others or on any failure. Read from the same cached answers the score
    came from, section by section, so it costs no second request.

    Why: told only "62% AI - rewrite the generic paragraphs", a writer guesses. ZeroGPT
    highlights the exact lines - stock hooks, lists of three, definitions - and those are
    the ones a fix round should rewrite."""
    if AI_DETECTOR_PROVIDER != "zerogpt" or not AI_DETECTOR_API_KEY:
        return []
    out: list[str] = []
    try:
        for section in split_sections(text)[:MAX_SECTIONS]:
            data = _zerogpt_data(section)
            found = data.get("gpt_generated_sentences") or data.get("h") or []
            out += [" ".join(str(s).split()) for s in found if str(s).strip()]
    except Exception as e:
        log.info(f"flagged sentences unavailable: {e}")
        return []
    return list(dict.fromkeys(out))


_PROVIDERS = {
    "gptzero": _gptzero,
    "sapling": _sapling,
    "originality": _originality,
    "zerogpt": _zerogpt,
}


def detector_enabled() -> bool:
    return bool(AI_DETECTOR_PROVIDER in _PROVIDERS
                and AI_DETECTOR_API_KEY)


# ── Sections ─────────────────────────────────────────────────────────────────


def _pack(pieces: list[str], limit: int, joiner: str) -> list[str]:
    """Greedily join consecutive pieces while they fit."""
    out: list[str] = []
    current = ""
    for piece in pieces:
        candidate = f"{current}{joiner}{piece}" if current else piece
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            out.append(current)
        current = piece
    if current:
        out.append(current)
    return out


def _split_oversized(paragraph: str, limit: int) -> list[str]:
    """A paragraph too big for one request: split between sentences, and only split a
    sentence itself - at a word - when a single sentence is over the limit."""
    sentences: list[str] = []
    for sentence in _SENTENCE_SPLIT.split(paragraph.strip()):
        if len(sentence) <= limit:
            sentences.append(sentence)
            continue
        sentences.extend(_pack(sentence.split(), limit, " "))
    return _pack(sentences, limit, " ")


def split_sections(text: str, limit: int | None = None) -> list[str]:
    """Cut copy into sections that each fit one detector request.

    Paragraph boundaries first, because a detector handed half a sentence scores broken
    text rather than the writing. A trailing section too small to score reliably is
    folded into the one before it when the two still fit together.
    """
    limit = limit or SECTION_CHARS
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= limit:
        return [text]

    pieces: list[str] = []
    for paragraph in _PARAGRAPH_SPLIT.split(text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        pieces.extend([paragraph] if len(paragraph) <= limit
                      else _split_oversized(paragraph, limit))
    sections = _pack(pieces, limit, "\n\n")

    if (len(sections) > 1 and len(sections[-1]) < MIN_SECTION_CHARS
            and len(sections[-2]) + 2 + len(sections[-1]) <= limit):
        sections[-2] = f"{sections[-2]}\n\n{sections[-1]}"
        sections.pop()
    return sections


# ── Scoring ──────────────────────────────────────────────────────────────────


def _score_one(fn, section: str) -> int:
    """One section, with one retry. A long article makes several calls, so a single
    dropped request would otherwise fail the whole document far more often than a
    short post ever fails."""
    try:
        return max(0, min(100, fn(section)))
    except Exception as first:
        log.info(f"AI detector section retry after: {first}")
        return max(0, min(100, fn(section)))


def detect_ai_breakdown(text: str) -> dict:
    """Score copy of any length. Raises on failure - never a partial verdict.

    Returns:
        score    - length-weighted average across sections (the overall estimate)
        worst    - the highest-scoring section
        sections - [{"chars": n, "score": s}] in document order
    """
    fn = _PROVIDERS.get(AI_DETECTOR_PROVIDER)
    if not fn:
        raise RuntimeError(f"unknown AI_DETECTOR_PROVIDER: {AI_DETECTOR_PROVIDER!r}")
    if not AI_DETECTOR_API_KEY:
        raise RuntimeError("AI_DETECTOR_API_KEY not set")

    sections = split_sections(text)
    if not sections:
        raise ValueError("no text to score")
    if len(sections) > MAX_SECTIONS:
        raise ValueError(f"copy needs {len(sections)} sections to scan, over the "
                         f"{MAX_SECTIONS}-section limit; not scoring part of it as the whole")

    if len(sections) == 1:
        scores = [_score_one(fn, sections[0])]
    else:
        # A `with` block, not a pool left lying around: this runs inside the web process,
        # and threads that outlive their work are memory that never comes back.
        with ThreadPoolExecutor(max_workers=min(4, len(sections))) as pool:
            scores = list(pool.map(lambda s: _score_one(fn, s), sections))

    sizes = [len(s) for s in sections]
    weighted = sum(score * size for score, size in zip(scores, sizes)) / sum(sizes)
    return {
        "score": int(round(weighted)),
        "worst": max(scores),
        "sections": [{"chars": size, "score": score} for size, score in zip(sizes, scores)],
    }


def detect_ai_score(text: str) -> int:
    """0..100 AI-likeness from the configured real detector - the overall estimate.
    Raises on failure. For the per-section picture use `detect_ai_breakdown`."""
    return detect_ai_breakdown(text)["score"]


#: So a caller holding the scoring function can ask for the sections too, without a
#: second import path - see ContentQuality.ai_score.
detect_ai_score.breakdown = detect_ai_breakdown


def get_detector():
    """Return a callable(text)->0..100 if a real detector is configured, else None.
    The callable carries `.breakdown` for the per-section result."""
    if not detector_enabled():
        return None
    log.info(f"AI detector active: {AI_DETECTOR_PROVIDER}")
    return detect_ai_score
