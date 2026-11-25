"""Put a document into the knowledge base - as a new version when it already exists.

Uploading a document again is how a company updates it. The new text becomes a new
version; searches keep reading the old version until the new one is fully written, then
switch in one statement (kb_activate_version). Old versions stay, so "what did the pricing
sheet say last month" has an answer.

An identical re-upload is not a version at all. Within a new version, every piece whose
words did not change keeps the embedding it already had: a 200-page document with one
edited page costs a few embeddings, not two hundred pages of them.

Embeddings are best effort here. When the provider is rate-limited, pieces are saved
without a vector and are searchable by their words at once; `embed_pending` fills the
vectors in later. Nothing waits on the provider, and nothing is lost to it.
"""

from __future__ import annotations

from datetime import timedelta

from app.core.embedding_client import EMBED_SPACE, embed_texts
from app.core.logger import get_logger
from app.services.knowledge_base.chunker import chunk, content_hash
from app.services.knowledge_base.store import KnowledgeStore, PostgresKnowledgeStore

log = get_logger(__name__)

#: Versions of one document whose text is kept, newest first.
KEEP_VERSIONS = 5
#: A version still 'processing' this long after it started was abandoned mid-write.
STALE_AFTER = timedelta(minutes=30)


def _embed_input(section: str, content: str) -> str:
    """The heading travels with the words it heads: 'Enterprise' under 'Pricing' is about
    a price, and the vector should know it."""
    return f"{section}\n\n{content}" if section else content


def ingest_text(company_id: str, source_key: str, title: str, text: str, *,
                mime: str | None = None, created_by: str | None = None,
                store: KnowledgeStore | None = None) -> dict:
    store = store or PostgresKnowledgeStore()
    text = (text or "").strip()
    if not text:
        raise ValueError("The document has no text to index.")

    doc = store.find_document(company_id, source_key) or store.create_document(
        company_id, source_key, title, mime)
    digest = content_hash(text)
    latest = store.latest_version(doc["id"])
    if (latest and latest.get("content_hash") == digest and latest.get("status") == "ready"
            and not doc.get("deleted_at")):
        return {"document_id": doc["id"], "version": latest["version"], "status": "unchanged",
                "chunks": latest.get("chunk_count") or 0, "embedded_now": 0, "reused": 0, "pending": 0}

    version = (latest["version"] + 1) if latest else 1
    v = store.create_version(doc["id"], company_id, version, digest, len(text), created_by)
    try:
        pieces = chunk(text)
        if not pieces:
            raise ValueError("No readable text after splitting the document.")

        known = store.known_embeddings(company_id, doc["id"], sorted({p.content_hash for p in pieces}),
                                       EMBED_SPACE)
        missing = [p for p in pieces if p.content_hash not in known]
        fresh = embed_texts([_embed_input(p.section, p.content) for p in missing]) if missing else []
        new_vectors = {p.content_hash: vec for p, vec in zip(missing, fresh) if vec}

        rows, pending = [], 0
        for p in pieces:
            vec = known.get(p.content_hash) or new_vectors.get(p.content_hash)
            pending += vec is None
            rows.append({
                "company_id": company_id, "document_id": doc["id"], "version_id": v["id"],
                "version": version, "ordinal": p.ordinal, "section": p.section or None,
                "content": p.content, "content_hash": p.content_hash, "token_count": p.token_count,
                "embedding": vec, "embed_space": EMBED_SPACE if vec else None,
            })
        store.insert_chunks(rows)
        store.activate(v["id"], len(rows))
    except Exception as e:
        store.fail(v["id"], str(e))
        log.error(f"kb ingest failed [{company_id[:8]}] {source_key} v{version}: {e}")
        raise

    # Old versions keep their text only so long: a document edited weekly would otherwise
    # store every draft of itself forever.
    try:
        store.prune_versions(doc["id"], KEEP_VERSIONS)
    except Exception as e:  # noqa: BLE001 - the new version is live either way
        log.warning(f"kb prune failed for {source_key}: {e}")
    reused = sum(1 for p in pieces if p.content_hash in known)
    log.info(f"kb[{company_id[:8]}] {source_key} v{version}: {len(rows)} pieces, "
             f"{reused} reused, {len(new_vectors)} embedded, {pending} pending")
    return {"document_id": doc["id"], "version": version, "status": "created", "chunks": len(rows),
            "embedded_now": len(new_vectors), "reused": reused, "pending": pending}


def embed_pending(limit: int = 200, *, store: KnowledgeStore | None = None) -> int:
    """Give vectors to pieces saved without one. Run on the heartbeat; returns how many."""
    store = store or PostgresKnowledgeStore()
    rows = store.unembedded(limit)
    if not rows:
        return 0
    vectors = embed_texts([_embed_input(r.get("section") or "", r["content"]) for r in rows])
    done = 0
    for r, vec in zip(rows, vectors):
        if vec:
            store.set_embedding(r["company_id"], r["id"], vec, EMBED_SPACE)
            done += 1
    if done:
        log.info(f"kb: embedded {done}/{len(rows)} pending pieces")
    return done


def _file_key(file_id: str) -> str:
    return f"file:{file_id}"


def index_stored_file(company_id: str, file_id: str, filename: str, s3_key: str,
                      size_bytes: int | None = None, created_by: str | None = None) -> dict | None:
    """Index a file uploaded on the Documents page. Only formats we can read and sizes the
    document reader accepts; anything else is stored but not searchable, and says so in
    the log rather than failing the upload."""
    from pathlib import Path

    from app.services.company.company_document_service import (
        ALLOWED_SUFFIXES, KB_TEXT_CHARS, MAX_BYTES, extract_text,
    )
    from app.services.object_storage import object_store

    if Path(filename).suffix.lower() not in ALLOWED_SUFFIXES:
        return None
    if size_bytes and size_bytes > MAX_BYTES:
        log.info(f"kb: {filename} is over {MAX_BYTES} bytes - stored, not indexed")
        return None
    text = extract_text(filename, object_store.get_bytes(s3_key), limit=KB_TEXT_CHARS)
    if not text:
        log.info(f"kb: no readable text in {filename} - stored, not indexed")
        return None
    return ingest_text(company_id, _file_key(file_id), filename, text,
                       mime=Path(filename).suffix.lower().lstrip(".") or None, created_by=created_by)


def forget_stored_file(company_id: str, file_id: str) -> bool:
    """A Documents-page file was deleted: its text goes from the knowledge base too."""
    return PostgresKnowledgeStore().delete_document(company_id, _file_key(file_id))


class PendingEmbeddings:
    """The heartbeat's handle on embed_pending: a few rounds per tick, stopping as soon as
    a round embeds nothing (all done, or the provider is resting)."""

    def run_once(self, rounds: int = 10) -> int:
        # Uploads index in a background thread; a restart mid-write leaves a version that
        # says 'processing' forever. Fail and clean those first.
        try:
            stale = PostgresKnowledgeStore().stale_processing(STALE_AFTER)
            if stale:
                log.warning(f"kb: {stale} interrupted version(s) marked failed")
        except Exception as e:  # noqa: BLE001
            log.warning(f"kb stale-version check failed: {e}")
        total = 0
        for _ in range(rounds):
            n = embed_pending()
            total += n
            if not n:
                break
        return total
