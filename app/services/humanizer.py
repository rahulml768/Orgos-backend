"""
Real AI-humanizer service.

Replaces the prompt-based rewrite in ContentQuality with a purpose-built humanizer
(StealthGPT today) when HUMANIZER_PROVIDER + HUMANIZER_API_KEY are set.

Why bother: our own `humanize` is one LLM prompt asking an LLM to sound less like an LLM.
It reliably moves the things it is told to move — contractions, sentence-length variance,
a fixed cliché list — which is exactly what our internal heuristic measures, so the score
collapses (22 -> 8) while a real detector is unmoved (ZeroGPT: 70.5% AI). Rewriting LLM
text with an LLM leaves LLM text. A dedicated service attacks the thing detectors actually
measure, so it is worth a try — but it is NOT a guarantee (published bypass rates sit
around 70%, not 100%).

Deliberately NOT used: the provider's own self-reported score. StealthGPT returns
`howLikelyToBeDetected`, whose name says one thing and whose docs say the opposite
("higher = more human-like") — and either way it is the vendor grading its own homework.
ContentQuality scores the OUTPUT with the independently configured AI_DETECTOR_PROVIDER.
A humanizer never certifies itself.

Network/parse failures raise — ContentQuality catches and falls back to the LLM rewrite.
"""

from app.core.config import HUMANIZER_API_KEY, HUMANIZER_PROVIDER
from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

# Humanizer APIs bill by word and cap request size; keep requests bounded.
_MAX_CHARS = 9000

# StealthGPT tone ladder mapped to our content types. "College" is the neutral
# professional register; a blog gets the looser voice.
_TONE = {
    "blog": "College",
    "website": "College",
    "third_party": "PhD",
}


def _stealthgpt(text: str, content_type: str = "blog") -> str:
    """https://docs.stealthgpt.ai — POST /api/stealthify, humanized text in `result`."""
    res = get_client().post(
        "https://stealthgpt.ai/api/stealthify",
        headers={"api-token": HUMANIZER_API_KEY, "Content-Type": "application/json"},
        json={
            "prompt": text[:_MAX_CHARS],
            "rephrase": True,            # humanise what we wrote, don't write something new
            "tone": _TONE.get(content_type, "College"),
            "mode": "High",              # multi-pass; we care about output, not latency
            "business": False,
            "isMultilingual": True,
        },
        timeout=120,                     # multi-pass rewrites are slow
    )
    res.raise_for_status()
    out = (res.json() or {}).get("result")
    if not isinstance(out, str) or not out.strip():
        raise RuntimeError("stealthgpt: no `result` text in response")
    return out.strip()


_PROVIDERS = {
    "stealthgpt": _stealthgpt,
}


def humanizer_enabled() -> bool:
    return bool(HUMANIZER_PROVIDER and HUMANIZER_API_KEY and HUMANIZER_PROVIDER in _PROVIDERS)


def humanize_text(text: str, content_type: str = "blog") -> str:
    """Humanised text from the configured service. Raises on failure."""
    fn = _PROVIDERS.get(HUMANIZER_PROVIDER)
    if not fn:
        raise RuntimeError(f"unknown HUMANIZER_PROVIDER: {HUMANIZER_PROVIDER!r}")
    if not HUMANIZER_API_KEY:
        raise RuntimeError("HUMANIZER_API_KEY not set")
    return fn(text or "", content_type)


def get_humanizer():
    """Return a callable(text, content_type)->str if configured, else None."""
    if not humanizer_enabled():
        return None
    log.info(f"humanizer service active: {HUMANIZER_PROVIDER}")
    return humanize_text
