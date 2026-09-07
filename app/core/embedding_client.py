"""
Gemini embedding client - turns text into 1536-dim vectors for semantic memory.
Uses Google's OpenAI-compatible /embeddings endpoint via httpx (no new packages).

Why 1536: the memories.embedding column is vector(1536) (migrations 006/013).
gemini-embedding-001 supports Matryoshka output, so we request dimensions=1536
to match the existing column without any schema change.
"""
import threading
from collections import OrderedDict

import httpx
from app.core.config import GEMINI_API_KEY
from app.core.logger import get_logger

log = get_logger(__name__)

# ── Repeat lookups of the same string ────────────────────────────────────────
#
# ONE MESSAGE, EMBEDDED TWICE. A chat turn searches memory and looks for the people the
# message is about, and each path embeds the same sentence before it can search - measured
# at 1.75s a call, so the pair cost three and a half seconds of which half was a question
# already answered. The turn's budget for memory is a few seconds in total, and it was being
# spent asking the same thing twice.
#
# Keyed on the exact text, so nothing is ever answered with another string's vector. Small
# and FIFO because the value is entirely in the seconds either side of one turn: a vector is
# 1536 floats, and holding thousands to serve a hit rate that decays within a minute would
# trade a real cost for an imagined one.
_CACHE_MAX = 128
_cache: "OrderedDict[str, list[float]]" = OrderedDict()
_cache_lock = threading.Lock()


def _cached(text: str) -> list[float] | None:
    with _cache_lock:
        vec = _cache.get(text)
        if vec is not None:
            _cache.move_to_end(text)
        return vec


def _remember(text: str, vec: list[float]) -> None:
    with _cache_lock:
        _cache[text] = vec
        _cache.move_to_end(text)
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)

_EMBED_URL = "https://generativelanguage.googleapis.com/v1beta/openai/embeddings"
EMBED_MODEL = "gemini-embedding-001"
EMBED_DIM = 1536


def _request_target() -> tuple[str, dict]:
    """Same dual-format auth as gemini_client: AIza* uses ?key=, AQ.* uses Bearer."""
    headers: dict = {"Content-Type": "application/json"}
    key = GEMINI_API_KEY or ""
    if key.startswith("AIza"):
        return f"{_EMBED_URL}?key={key}", headers
    headers["Authorization"] = f"Bearer {key}"
    return _EMBED_URL, headers


def embed_text(text: str) -> list[float] | None:
    """
    Embed a single string → 1536-dim vector.
    Returns None on failure so callers can fall back to keyword search.
    """
    if not GEMINI_API_KEY:
        log.warning("GEMINI_API_KEY not set - embeddings disabled")
        return None
    text = (text or "").strip()
    if not text:
        return None
    hit = _cached(text)
    if hit is not None:
        return hit

    if _resting():
        return None
    payload = {"model": EMBED_MODEL, "input": text[:8000], "dimensions": EMBED_DIM}
    url, headers = _request_target()
    try:
        with httpx.Client(timeout=30) as c:
            res = c.post(url, headers=headers, json=payload)
        if res.status_code >= 400:
            _stand_aside(res.status_code, res.text)
            return None
        data = res.json()
        vec = data["data"][0]["embedding"]
        if len(vec) != EMBED_DIM:
            log.warning(f"Embedding dim mismatch: got {len(vec)}, expected {EMBED_DIM}")
        _remember(text, vec)
        return vec
    except Exception as e:
        log.error(f"Embedding request failed: {e}")
        return None


#: When the embedding provider has told us it has nothing, stop asking for a while.
#: Without this a depleted key was re-asked 320 times in twenty minutes, each a live HTTP
#: call with a 30s timeout, while every caller quietly accepted "no vector" and moved on.
_QUIET_UNTIL = 0.0
#: Billing does not resolve in the next second; a rate limit might.
_REST_BILLING = 900
_REST_RATELIMIT = 60


def _resting() -> bool:
    """True while the provider is being left alone. Logged once, not per call."""
    import time
    return time.monotonic() < _QUIET_UNTIL


def _stand_aside(status: int, body: str) -> None:
    global _QUIET_UNTIL
    import time
    depleted = "deplete" in (body or "").lower() or status in (402, 403)
    rest = _REST_BILLING if depleted else _REST_RATELIMIT
    if not _resting():
        log.error(f"embeddings unavailable ({status}) - standing aside for {rest}s. "
                  f"Semantic recall is off until then, so agents cannot see what was "
                  f"written before.")
    _QUIET_UNTIL = time.monotonic() + rest


async def embed_text_async(text: str) -> list[float] | None:
    """Async variant for the streaming path."""
    if not GEMINI_API_KEY:
        return None
    text = (text or "").strip()
    if not text:
        return None

    if _resting():
        return None
    payload = {"model": EMBED_MODEL, "input": text[:8000], "dimensions": EMBED_DIM}
    url, headers = _request_target()
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            res = await c.post(url, headers=headers, json=payload)
        if res.status_code >= 400:
            _stand_aside(res.status_code, res.text)
            return None
        data = res.json()
        return data["data"][0]["embedding"]
    except Exception as e:
        log.error(f"Async embedding request failed: {e}")
        return None
