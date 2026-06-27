"""
Content Quality — the "human touch" gate for written content.

Pipeline (polish): grammar fix → AI-likeness score → if too AI-like, humanise →
verify meaning preserved → re-score, bounded loop. So output reads human-written,
not like raw ChatGPT/Claude, WITHOUT changing what it actually says.

Honest notes:
  - Grammar: LanguageTool free API (Grammarly's API is enterprise-only).
  - AI-likeness: a transparent HEURISTIC (sentence-rhythm burstiness + AI-cliché
    density + contraction rate). Real detectors (GPTZero/Originality) are paid and
    unreliable — `ai_score` accepts an injected detector for when a key is added.
  - Meaning guard: embedding cosine similarity — a humanised rewrite that drifts
    from the original's meaning is rejected.
"""

import re
import statistics
from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

_LT_URL = "https://api.languagetool.org/v2/check"
MEANING_MIN_SIM = 0.82   # rewrite must stay this similar to the original
AI_TARGET = 25           # polish until estimated AI-likeness is below this
MAX_HUMANISE_ROUNDS = 3
MIN_HUMANISE_ROUNDS = 1  # ALWAYS humanise at least once — the heuristic under-detects,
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
_CONTRACTION = re.compile(r"\b\w+'(t|re|s|ll|ve|d|m)\b", re.IGNORECASE)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text or "") if s.strip()]


def ai_likeness(text: str) -> int:
    """Heuristic 0-100 (higher = more AI-like). Transparent proxy, not a verdict."""
    words = re.findall(r"\b\w+\b", text or "")
    if len(words) < 30:
        return 0
    sents = _sentences(text)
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


class ContentQuality:

    def __init__(self, ai_detector=None):
        # ai_detector: optional callable(text)->0..100 (real GPTZero/Originality).
        # When not injected, auto-use the configured real detector (env), if any.
        if ai_detector is None:
            try:
                from app.services.ai_detector import get_detector
                ai_detector = get_detector()
            except Exception as e:
                log.warning(f"AI detector init failed, using heuristic: {e}")
                ai_detector = None
        self._detector = ai_detector

    # ── Grammar (LanguageTool, free) ──────────────────────────────────────────

    def grammar_check(self, text: str) -> dict:
        if not text:
            return {"issues": 0, "corrected": text, "samples": []}
        try:
            res = get_client().post(_LT_URL, data={"text": text[:18000], "language": "en-US"}, timeout=15)
            if res.status_code >= 400:
                return {"issues": 0, "corrected": text, "samples": [], "error": f"HTTP {res.status_code}"}
            matches = res.json().get("matches", [])
        except Exception as e:
            log.warning(f"grammar check failed: {e}")
            return {"issues": 0, "corrected": text, "samples": []}

        corrected = self._apply(text, matches)
        samples = [m.get("message", "")[:90] for m in matches[:5]]
        return {"issues": len(matches), "corrected": corrected, "samples": samples}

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
        if self._detector:
            try:
                return int(self._detector(text))
            except Exception as e:
                log.warning(f"ai detector failed, using heuristic: {e}")
        return ai_likeness(text)

    # ── Humanise (type-aware, meaning-preserving) ─────────────────────────────

    def humanize(self, text: str, content_type: str = "blog") -> str:
        tone = {
            "blog": "engaging and conversational, with a clear point of view and storytelling rhythm",
            "website": "concise, benefit-led and scannable, built to convert",
            "third_party": "authoritative and value-first, matching a neutral expert publication "
                           "(no salesy tone, earn the reader's trust)",
        }.get(content_type, "natural and human")
        try:
            from app.core.groq_client import get_groq
            resp = get_groq().chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=[
                    {"role": "system", "content":
                        "You are a human editor who rewrites AI-sounding drafts so they pass AI detectors "
                        "(ZeroGPT, GPTZero, Originality) as human-written. AI detectors flag text that is "
                        "too UNIFORM and too SMOOTH. Your job is to break that pattern HARD while keeping "
                        "the meaning identical.\n"
                        "DO THIS:\n"
                        "1) HIGH BURSTINESS — slam short sentences against long ones. Three-word sentences. "
                        "Then a long, winding one that doubles back on itself. Real writing is lumpy.\n"
                        "2) Start sentences with And, But, So, Because, Look, Honestly. Use sentence "
                        "fragments. Trail off with em-dashes —\n"
                        "3) Contractions everywhere (we're, don't, it's, that's, you'll, here's).\n"
                        "4) Add a real human voice: an aside in (parentheses), a rhetorical question, a "
                        "blunt opinion, a concrete specific detail or number.\n"
                        "5) DELETE every AI tell: 'in conclusion', 'furthermore', 'moreover', 'it's "
                        "important to note', 'delve into', 'leverage', 'seamless', 'robust', 'in today's', "
                        "'when it comes to', 'a testament to', 'navigating the', 'elevate', 'game-changer'.\n"
                        "6) Cut filler and hedging. Be direct. Vary your paragraph lengths too — some one "
                        "line, some four.\n"
                        "HARD CONSTRAINTS: Do NOT change facts, numbers, claims, names or the core message. "
                        "Keep all headings/structure. Output ONLY the rewritten text, nothing else."},
                    {"role": "user", "content":
                        f"Rewrite this in a {tone} voice so it reads unmistakably human and beats AI "
                        f"detectors. Keep the meaning exact:\n\n{text[:8000]}"},
                ],
                temperature=0.92, max_tokens=2600)
            return (resp.choices[0].message.content or "").strip() or text
        except Exception as e:
            log.warning(f"humanize failed: {e}")
            return text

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
        rounds, ai_now = 0, ai_before
        # ALWAYS humanise at least MIN_HUMANISE_ROUNDS — the heuristic under-detects
        # real AI text, so we must not let a low score skip the de-AI rewrite. Keep
        # going while still too AI-like, up to MAX rounds.
        while (rounds < MIN_HUMANISE_ROUNDS or ai_now > target) and rounds < MAX_HUMANISE_ROUNDS:
            rewrite = self.humanize(current, content_type)
            if rewrite and rewrite != current and self.meaning_preserved(text, rewrite):
                current = rewrite
                ai_now = self.ai_score(current)
            else:
                break  # drifted or no change → keep what we have
            rounds += 1
        return {
            "final": current,
            "content_type": content_type,
            "grammar_issues_fixed": gram.get("issues", 0),
            "ai_score_before": ai_before,
            "ai_score_after": ai_now,
            "humanise_rounds": rounds,
            "passed": ai_now <= target,
        }
