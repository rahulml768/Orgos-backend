"""
Gemini embedding client — turns text into 1536-dim vectors for semantic memory.
Uses Google's OpenAI-compatible /embeddings endpoint via httpx (no new packages).

Why 1536: the memories.embedding column is vector(1536) (migrations 006/013).
gemini-embedding-001 supports Matryoshka output, so we request dimensions=1536
to match the existing column without any schema change.
"""
import httpx
from app.core.config import GEMINI_API_KEY
from app.core.logger import get_logger

log = get_logger(__name__)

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
        log.warning("GEMINI_API_KEY not set — embeddings disabled")
        return None
    text = (text or "").strip()
    if not text:
        return None

    payload = {"model": EMBED_MODEL, "input": text[:8000], "dimensions": EMBED_DIM}
    url, headers = _request_target()
    try:
        with httpx.Client(timeout=30) as c:
            res = c.post(url, headers=headers, json=payload)
        if res.status_code >= 400:
            log.error(f"Embedding error {res.status_code}: {res.text[:200]}")
            return None
        data = res.json()
        vec = data["data"][0]["embedding"]
        if len(vec) != EMBED_DIM:
            log.warning(f"Embedding dim mismatch: got {len(vec)}, expected {EMBED_DIM}")
        return vec
    except Exception as e:
        log.error(f"Embedding request failed: {e}")
        return None


async def embed_text_async(text: str) -> list[float] | None:
    """Async variant for the streaming path."""
    if not GEMINI_API_KEY:
        return None
    text = (text or "").strip()
    if not text:
        return None

    payload = {"model": EMBED_MODEL, "input": text[:8000], "dimensions": EMBED_DIM}
    url, headers = _request_target()
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            res = await c.post(url, headers=headers, json=payload)
        if res.status_code >= 400:
            log.error(f"Embedding error {res.status_code}: {res.text[:200]}")
            return None
        data = res.json()
        return data["data"][0]["embedding"]
    except Exception as e:
        log.error(f"Async embedding request failed: {e}")
        return None
