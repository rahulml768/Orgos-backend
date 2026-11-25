"""Find what a company's documents say about a question - with where each piece came from.

    question -> embedding (when the provider answers) + words
             -> kb_hybrid_search: dense and full-text candidates fused by RRF   (~50)
             -> rerank: a cross-encoder reads question and piece together      (top k)
             -> each result cited: document, version, section, position

Only current versions are searched; an older version is read on purpose, through the
version history, never by accident.
"""

from __future__ import annotations

from app.core.embedding_client import EMBED_SPACE, embed_text
from app.core.logger import get_logger
from app.services.knowledge_base.rerank import rerank
from app.services.knowledge_base.store import KnowledgeStore, PostgresKnowledgeStore

log = get_logger(__name__)

CANDIDATES = 50
DEFAULT_K = 8


def search(company_id: str, query: str, *, k: int = DEFAULT_K,
           document_ids: list[str] | None = None, as_of: str | None = None,
           store: KnowledgeStore | None = None) -> list[dict]:
    """`as_of` (YYYY-MM-DD or ISO time) reads the documents as they were then - the version
    of each that was current at that moment - instead of as they are now."""
    store = store or PostgresKnowledgeStore()
    query = (query or "").strip()
    if not query:
        return []
    vec = embed_text(query)   # None while the provider rests: words alone still find things
    try:
        if as_of:
            moment = as_of if "T" in as_of else f"{as_of}T23:59:59+00:00"
            versions = store.versions_as_of(company_id, moment, document_ids)
            candidates = store.search_versions(company_id, [v["id"] for v in versions], vec, query,
                                               EMBED_SPACE, limit=CANDIDATES)
        else:
            candidates = store.hybrid_search(company_id, vec, query, EMBED_SPACE,
                                             limit=CANDIDATES, document_ids=document_ids)
    except Exception as e:  # noqa: BLE001
        log.warning(f"kb search failed [{company_id[:8]}]: {e}")
        return []
    best = rerank(query, candidates, max(1, k))
    docs = store.documents(company_id, list({c["document_id"] for c in best}))
    out = []
    for c in best:
        d = docs.get(c["document_id"]) or {}
        title = d.get("title") or "Untitled document"
        where = f"{title} (v{c['version']})" + (f" > {c['section']}" if c.get("section") else "")
        out.append({
            "content": c["content"],
            "citation": where,
            "document": title,
            "document_id": c["document_id"],
            "version": c["version"],
            "section": c.get("section"),
            "position": c["ordinal"],
            "matched_by": [m for m, r in (("meaning", c.get("dense_rank")), ("words", c.get("sparse_rank"))) if r],
            "score": c.get("rerank_score", c.get("score")),
        })
    return out
