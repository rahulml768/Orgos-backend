"""Where the knowledge base lives. Today Postgres (pgvector + full-text, migration 150).

Everything above this file speaks in documents, versions, chunks and search results; only
this file knows about tables and RPCs. Moving to a dedicated search engine when one
company's corpus outgrows a Postgres partition means another class with these methods,
not a change to ingestion, retrieval or the agents.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

DOCS, VERSIONS, CHUNKS = "kb_documents", "kb_document_versions", "kb_chunks"
_INSERT_BATCH = 200


class KnowledgeStore(Protocol):
    def find_document(self, company_id: str, source_key: str) -> dict | None: ...
    def create_document(self, company_id: str, source_key: str, title: str, mime: str | None) -> dict: ...
    def latest_version(self, document_id: str) -> dict | None: ...
    def create_version(self, document_id: str, company_id: str, version: int, content_hash: str,
                       char_count: int, created_by: str | None) -> dict: ...
    def known_embeddings(self, company_id: str, document_id: str, hashes: list[str],
                         embed_space: str) -> dict[str, str]: ...
    def insert_chunks(self, rows: list[dict]) -> None: ...
    def activate(self, version_id: str, chunk_count: int) -> None: ...
    def fail(self, version_id: str, error: str) -> None: ...
    def unembedded(self, limit: int) -> list[dict]: ...
    def set_embedding(self, company_id: str, chunk_id: str, embedding: list[float], embed_space: str) -> None: ...
    def hybrid_search(self, company_id: str, embedding: list[float] | None, query: str,
                      embed_space: str, *, limit: int, document_ids: list[str] | None) -> list[dict]: ...
    def documents(self, company_id: str, ids: list[str]) -> dict[str, dict]: ...
    def versions(self, document_id: str) -> list[dict]: ...
    def delete_document(self, company_id: str, source_key: str) -> bool: ...


class PostgresKnowledgeStore:
    def __init__(self, db=None):
        self._db = db or supabase

    # ── Documents and versions ─────────────────────────────────────────────────

    def find_document(self, company_id, source_key):
        rows = (self._db.table(DOCS).select("*").eq("company_id", company_id)
                .eq("source_key", source_key).limit(1).execute().data)
        return rows[0] if rows else None

    def create_document(self, company_id, source_key, title, mime):
        return self._db.table(DOCS).insert({
            "company_id": company_id, "source_key": source_key, "title": title[:300], "mime": mime,
        }).execute().data[0]

    def latest_version(self, document_id):
        rows = (self._db.table(VERSIONS).select("*").eq("document_id", document_id)
                .order("version", desc=True).limit(1).execute().data)
        return rows[0] if rows else None

    def create_version(self, document_id, company_id, version, content_hash, char_count, created_by):
        return self._db.table(VERSIONS).insert({
            "document_id": document_id, "company_id": company_id, "version": version,
            "content_hash": content_hash, "char_count": char_count, "created_by": created_by,
        }).execute().data[0]

    def known_embeddings(self, company_id, document_id, hashes, embed_space):
        """hash -> stored vector for pieces this document already had, in this model's space.
        An unchanged paragraph in a new version is not paid for twice."""
        out: dict[str, str] = {}
        for start in range(0, len(hashes), 100):
            rows = (self._db.table(CHUNKS).select("content_hash, embedding")
                    .eq("company_id", company_id).eq("document_id", document_id)
                    .eq("embed_space", embed_space).in_("content_hash", hashes[start:start + 100])
                    .not_.is_("embedding", "null").execute().data or [])
            for r in rows:
                out.setdefault(r["content_hash"], r["embedding"])
        return out

    def insert_chunks(self, rows):
        for start in range(0, len(rows), _INSERT_BATCH):
            self._db.table(CHUNKS).insert(rows[start:start + _INSERT_BATCH]).execute()

    def activate(self, version_id, chunk_count):
        self._db.table(VERSIONS).update({"chunk_count": chunk_count}).eq("id", version_id).execute()
        self._db.rpc("kb_activate_version", {"p_version_id": version_id}).execute()

    def fail(self, version_id, error):
        self._db.table(VERSIONS).update({"status": "failed", "error": error[:500]}).eq("id", version_id).execute()

    # ── Embedding backfill ─────────────────────────────────────────────────────

    def unembedded(self, limit):
        return (self._db.table(CHUNKS).select("id, company_id, content, section")
                .is_("embedding", "null").order("created_at").limit(limit).execute().data or [])

    def set_embedding(self, company_id, chunk_id, embedding, embed_space):
        (self._db.table(CHUNKS).update({"embedding": embedding, "embed_space": embed_space})
         .eq("company_id", company_id).eq("id", chunk_id).execute())

    # ── Search ─────────────────────────────────────────────────────────────────

    def hybrid_search(self, company_id, embedding, query, embed_space, *, limit, document_ids):
        return self._db.rpc("kb_hybrid_search", {
            "p_company_id": company_id, "p_query_embedding": embedding, "p_query": query,
            "p_embed_space": embed_space, "p_limit": limit, "p_document_ids": document_ids,
        }).execute().data or []

    def documents(self, company_id, ids):
        if not ids:
            return {}
        rows = (self._db.table(DOCS).select("id, title, source_key, current_version, updated_at")
                .eq("company_id", company_id).in_("id", list(ids)).execute().data or [])
        return {r["id"]: r for r in rows}

    def versions(self, document_id):
        return (self._db.table(VERSIONS).select("version, status, char_count, chunk_count, created_at, superseded_at, created_by")
                .eq("document_id", document_id).order("version", desc=True).execute().data or [])

    def delete_document(self, company_id, source_key):
        doc = self.find_document(company_id, source_key)
        if not doc:
            return False
        now = datetime.now(timezone.utc).isoformat()
        (self._db.table(CHUNKS).update({"is_current": False})
         .eq("company_id", company_id).eq("document_id", doc["id"]).eq("is_current", True).execute())
        self._db.table(DOCS).update({"deleted_at": now}).eq("id", doc["id"]).execute()
        return True
