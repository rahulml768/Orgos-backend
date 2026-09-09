"""
Embedding client - turns text into 1536-dim vectors for semantic memory.

Two providers, both speaking the OpenAI /embeddings shape over httpx (no new packages):
the 0G compute router, which is where this workspace's vectors live, and Gemini, which
is where they used to. `EMBED_PROVIDER` picks one.

Why 1536: memories.embedding is vector(1536) (migrations 006/013). Both models accept a
`dimensions` argument and return 1536, so the provider can change without a migration -
which is exactly what makes the danger below easy to miss.

THERE IS NO FALLBACK BETWEEN PROVIDERS, AND THAT IS DELIBERATE.

Falling back would be the obvious kindness and it would quietly corrupt the store. Two
models embed the same sentence into two unrelated coordinate systems; a cosine between
them is not a weaker signal, it is noise wearing the shape of a score. One column holding
both means a search returns whichever rows happen to align by accident, and nothing
anywhere reports a problem - every row is present, every query succeeds, every answer is
wrong. So when the configured provider is down, this returns None and callers fall back
to keyword search, which is honestly worse rather than invisibly broken.

For the same reason `EMBED_PROVIDER` is not a runtime preference. Changing it invalidates
every vector already stored, and it has to be changed together with:

    py scripts/backfill_embeddings.py --all
"""
import threading
from collections import OrderedDict

import httpx
from app.core.config import (EMBED_PROVIDER, GEMINI_API_KEY, ZEROG_BASE_URL,
                             ZEROG_EMBED_MODEL, ZEROG_LLM_API_KEY)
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

_GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/embeddings"
_GEMINI_MODEL = "gemini-embedding-001"
EMBED_DIM = 1536

#: Which model's coordinate system the stored vectors are in. Read it, never assume it -
#: a row embedded by one provider and searched by the other returns nonsense silently.
EMBED_MODEL = ZEROG_EMBED_MODEL if EMBED_PROVIDER == "zerog" else _GEMINI_MODEL
EMBED_SPACE = f"{EMBED_PROVIDER}:{EMBED_MODEL}"


def _api_key() -> str:
    return (ZEROG_LLM_API_KEY if EMBED_PROVIDER == "zerog" else GEMINI_API_KEY) or ""


def _request_target() -> tuple[str, dict]:
    """URL and headers for the configured provider.

    Gemini keeps its dual-format auth (AIza* goes in the query string, AQ.* as a bearer);
    the 0G router is plain OpenAI-style bearer auth.
    """
    headers: dict = {"Content-Type": "application/json"}
    key = _api_key()
    if EMBED_PROVIDER == "zerog":
        headers["Authorization"] = f"Bearer {key}"
        return f"{ZEROG_BASE_URL}/embeddings", headers
    if key.startswith("AIza"):
        return f"{_GEMINI_URL}?key={key}", headers
    headers["Authorization"] = f"Bearer {key}"
    return _GEMINI_URL, headers


def embed_text(text: str) -> list[float] | None:
    """
    Embed a single string → 1536-dim vector.
    Returns None on failure so callers can fall back to keyword search.
    """
    if not _api_key():
        log.warning(f"no API key for embedding provider '{EMBED_PROVIDER}' - "
                    "embeddings disabled")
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


#: Most rows a single request may carry. The 0G router refuses more than 20 outright
#: ("batch size is invalid, it should not be larger than 20"), and a rejected batch costs
#: the same round trip as a good one, so the cap is enforced here rather than discovered.
_MAX_BATCH = 20 if EMBED_PROVIDER == "zerog" else 100


def embed_texts(texts: list[str]) -> list[list[float] | None]:
    """Embed many strings, in provider-sized batches. One None per string that failed.

    Same vectors as `embed_text`, at roughly a third of the cost per row: the round trip
    dominates a single embedding, so twenty in one request take about as long as three
    sent separately. Written for the backfill, where the difference is half an hour.

    Order is preserved by the response's own `index`, never by arrival: a provider is
    entitled to return them in any order, and a vector silently attached to its
    neighbour's row is the one failure here that no later check would catch.
    """
    out: list[list[float] | None] = [None] * len(texts)
    if not texts or not _api_key() or _resting():
        return out

    url, headers = _request_target()
    for start in range(0, len(texts), _MAX_BATCH):
        chunk = texts[start:start + _MAX_BATCH]
        payload = {"model": EMBED_MODEL, "input": [t[:8000] for t in chunk],
                   "dimensions": EMBED_DIM}
        try:
            with httpx.Client(timeout=180) as c:
                res = c.post(url, headers=headers, json=payload)
            if res.status_code >= 400:
                _stand_aside(res.status_code, res.text)
                return out
            for item in res.json().get("data") or []:
                i = item.get("index")
                if isinstance(i, int) and 0 <= i < len(chunk):
                    out[start + i] = item.get("embedding")
        except Exception as e:
            log.error(f"Batch embedding request failed: {e}")
    return out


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
    if not _api_key():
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
