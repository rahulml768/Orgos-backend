"""Reorder retrieved pieces by how well each answers the question.

Hybrid retrieval finds candidates fast but judges them crudely: a vector is one point per
piece, and full-text counts words. A cross-encoder reads the question and each piece
together, which is what tells "Enterprise includes SSO" from "SSO is on the roadmap".

Cohere Rerank when COHERE_API_KEY is set. Without it - or when the call fails - the
fused order stands: retrieval still works, it is only less sharp, and never down.
"""

from __future__ import annotations

import os

import httpx

from app.core.logger import get_logger

log = get_logger(__name__)

COHERE_URL = "https://api.cohere.com/v2/rerank"
COHERE_MODEL = os.getenv("COHERE_RERANK_MODEL", "rerank-v3.5")
_TIMEOUT = 10.0
_warned = False


def _key() -> str:
    return (os.getenv("COHERE_API_KEY") or "").strip()


def rerank(query: str, candidates: list[dict], top_n: int) -> list[dict]:
    """`candidates` in fused order, each with "content" (and "section"). Returns up to
    `top_n` of them, best first, each with "rerank_score" when a reranker ran."""
    global _warned
    if not candidates:
        return []
    key = _key()
    if not key or not (query or "").strip():
        if not key and not _warned:
            log.info("knowledge base: COHERE_API_KEY not set - using hybrid order without reranking")
            _warned = True
        return candidates[:top_n]
    docs = [(f"{c.get('section')}\n\n" if c.get("section") else "") + (c.get("content") or "")
            for c in candidates]
    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            res = client.post(COHERE_URL, headers={"Authorization": f"Bearer {key}"},
                              json={"model": COHERE_MODEL, "query": query, "documents": docs,
                                    "top_n": min(top_n, len(docs))})
        res.raise_for_status()
        out = []
        for r in res.json().get("results") or []:
            i = r.get("index")
            if isinstance(i, int) and 0 <= i < len(candidates):
                out.append({**candidates[i], "rerank_score": r.get("relevance_score")})
        return out or candidates[:top_n]
    except Exception as e:  # noqa: BLE001 - reranking is an improvement, never a dependency
        log.warning(f"knowledge base: rerank failed, keeping hybrid order: {e}")
        return candidates[:top_n]
