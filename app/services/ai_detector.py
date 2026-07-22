"""
Real AI-content detector.

Replaces the transparent heuristic in ContentQuality with a genuine detector
(GPTZero / Sapling / Originality.ai) when AI_DETECTOR_PROVIDER + AI_DETECTOR_API_KEY
are set. Returns a 0..100 "AI-likeness" score so the humanise gate can fire on a
real signal instead of a proxy.

All providers normalise to: 0 = definitely human, 100 = definitely AI.
Network/parse failures raise - ContentQuality catches and falls back to heuristic.
"""

from app.core.config import AI_DETECTOR_PROVIDER, AI_DETECTOR_API_KEY
from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

# Detector APIs cap input size; keep requests bounded and cheap.
_MAX_CHARS = 12000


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
        prob = (doc.get("class_probabilities") or {}).get("ai", 0.0)
    return int(round(float(prob) * 100))


def _sapling(text: str) -> int:
    """https://sapling.ai - returns score 0..1 (probability AI-generated)."""
    res = get_client().post(
        "https://api.sapling.ai/api/v1/aidetect",
        json={"key": AI_DETECTOR_API_KEY, "text": text[:_MAX_CHARS]},
        timeout=30,
    )
    res.raise_for_status()
    return int(round(float(res.json().get("score", 0.0)) * 100))


def _originality(text: str) -> int:
    """https://originality.ai - scores.ai is 0..1 probability AI."""
    res = get_client().post(
        "https://api.originality.ai/api/v1/scan/ai",
        headers={"X-OAI-API-KEY": AI_DETECTOR_API_KEY, "Content-Type": "application/json"},
        json={"content": text[:_MAX_CHARS]},
        timeout=30,
    )
    res.raise_for_status()
    return int(round(float((res.json().get("score") or {}).get("ai", 0.0)) * 100))


def _zerogpt(text: str) -> int:
    """ZeroGPT via RapidAPI - data.is_gpt_generated is already 0..100.

    Worth having even though the others exist: it's the detector people actually paste
    their copy into to check us, and a gate is only useful if it optimises against the
    scoreboard that will judge the work. Set AI_DETECTOR_API_KEY to your RapidAPI key.
    """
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
    data = (res.json() or {}).get("data") or {}
    score = data.get("is_gpt_generated")
    if score is None:
        # Some responses only carry the human side; derive rather than assume 0 (a
        # silent 0 would read as "certified human" and wave AI copy straight through).
        human = data.get("is_human_written")
        if human is None:
            raise RuntimeError("zerogpt: no is_gpt_generated / is_human_written in response")
        score = 100.0 - float(human)
    return int(round(float(score)))


_PROVIDERS = {
    "gptzero": _gptzero,
    "sapling": _sapling,
    "originality": _originality,
    "zerogpt": _zerogpt,
}


def detector_enabled() -> bool:
    return bool(AI_DETECTOR_PROVIDER and AI_DETECTOR_API_KEY and AI_DETECTOR_PROVIDER in _PROVIDERS)


def detect_ai_score(text: str) -> int:
    """0..100 AI-likeness from the configured real detector. Raises on failure."""
    fn = _PROVIDERS.get(AI_DETECTOR_PROVIDER)
    if not fn:
        raise RuntimeError(f"unknown AI_DETECTOR_PROVIDER: {AI_DETECTOR_PROVIDER!r}")
    if not AI_DETECTOR_API_KEY:
        raise RuntimeError("AI_DETECTOR_API_KEY not set")
    return max(0, min(100, fn(text or "")))


def get_detector():
    """Return a callable(text)->0..100 if a real detector is configured, else None."""
    if not detector_enabled():
        return None
    log.info(f"AI detector active: {AI_DETECTOR_PROVIDER}")
    return detect_ai_score
