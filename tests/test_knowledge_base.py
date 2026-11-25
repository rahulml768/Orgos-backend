"""The knowledge base: chunking, versioned ingestion, hybrid retrieval with rerank and citations.

The store is an in-memory stand-in with the same contract as PostgresKnowledgeStore, so the
ingestion and retrieval rules are tested without a database; the SQL (migration 150) is the
store's own concern.
"""

import itertools

import pytest

from app.services.knowledge_base import chunker, ingest, rerank, retrieval


# ── Chunker ────────────────────────────────────────────────────────────────────

DOC = """# Pricing

## Starter
Starter costs 10 a month and includes one department.

## Enterprise
Enterprise includes SSO, audit logs and a named account manager.

# Refund policy
Refunds are available within 14 days of purchase.
"""


def test_pieces_follow_the_documents_own_sections():
    pieces = chunker.chunk(DOC)
    by_section = {p.section: p.content for p in pieces}
    assert "Pricing > Enterprise" in by_section
    assert "SSO" in by_section["Pricing > Enterprise"]
    assert "Refund policy" in by_section
    # A piece never mixes two topics.
    assert not any("Refunds" in p.content and "SSO" in p.content for p in pieces)


def test_a_long_section_is_cut_with_overlap_and_no_piece_is_oversized():
    para = " ".join(f"Sentence number {i} about onboarding." for i in range(1500))
    pieces = chunker.chunk(f"# Onboarding\n\n{para}")
    assert len(pieces) > 3
    assert all(p.token_count <= chunker.MAX_TOKENS + chunker.OVERLAP_TOKENS for p in pieces)
    # Consecutive pieces share words at the cut.
    assert set(pieces[0].content.split()[-20:]) & set(pieces[1].content.split()[:40])


def test_whitespace_does_not_change_a_pieces_identity():
    assert chunker.content_hash("a  b\nc") == chunker.content_hash("a b c")


# ── An in-memory store with the PostgresKnowledgeStore contract ────────────────

class FakeStore:
    def __init__(self):
        self.docs, self.versions, self.chunks = [], [], []
        self.ids = itertools.count(1)
        self.clock = itertools.count(1)

    def now(self):
        """Strictly increasing ISO times, so 'before' and 'after' are unambiguous."""
        return f"2026-11-{10 + next(self.clock):02d}T12:00:00+00:00"

    def _id(self):
        return f"id{next(self.ids)}"

    def find_document(self, company_id, source_key):
        return next((d for d in self.docs if d["company_id"] == company_id and d["source_key"] == source_key), None)

    def create_document(self, company_id, source_key, title, mime):
        d = {"id": self._id(), "company_id": company_id, "source_key": source_key, "title": title,
             "deleted_at": None, "current_version": None}
        self.docs.append(d)
        return d

    def latest_version(self, document_id):
        vs = [v for v in self.versions if v["document_id"] == document_id]
        return max(vs, key=lambda v: v["version"]) if vs else None

    def create_version(self, document_id, company_id, version, content_hash, char_count, created_by):
        v = {"id": self._id(), "document_id": document_id, "company_id": company_id, "version": version,
             "content_hash": content_hash, "status": "processing", "chunk_count": 0,
             "created_at": self.now(), "superseded_at": None}
        self.versions.append(v)
        return v

    def known_embeddings(self, company_id, document_id, hashes, embed_space):
        return {c["content_hash"]: c["embedding"] for c in self.chunks
                if c["document_id"] == document_id and c["content_hash"] in hashes
                and c["embedding"] is not None and c["embed_space"] == embed_space}

    def insert_chunks(self, rows):
        for r in rows:
            self.chunks.append({**r, "id": self._id(), "is_current": False})

    def activate(self, version_id, chunk_count):
        v = next(v for v in self.versions if v["id"] == version_id)
        for c in self.chunks:
            if c["document_id"] == v["document_id"]:
                c["is_current"] = c["version_id"] == version_id
        for other in self.versions:
            if other["document_id"] == v["document_id"] and other is not v and not other["superseded_at"]:
                other["superseded_at"] = self.now()
        v.update(status="ready", chunk_count=chunk_count)
        next(d for d in self.docs if d["id"] == v["document_id"])["current_version"] = v["version"]

    def fail(self, version_id, error):
        next(v for v in self.versions if v["id"] == version_id).update(status="failed", error=error)
        self.chunks = [c for c in self.chunks if c["version_id"] != version_id]

    def prune_versions(self, document_id, keep):
        latest = self.latest_version(document_id)
        if not latest or latest["version"] <= keep:
            return 0
        gone = {v["id"] for v in self.versions
                if v["document_id"] == document_id and v["version"] <= latest["version"] - keep}
        self.versions = [v for v in self.versions if v["id"] not in gone]
        self.chunks = [c for c in self.chunks if c["version_id"] not in gone]   # cascade
        return len(gone)

    def delete_document(self, company_id, source_key):
        d = self.find_document(company_id, source_key)
        if not d:
            return False
        self.docs.remove(d)
        self.versions = [v for v in self.versions if v["document_id"] != d["id"]]
        self.chunks = [c for c in self.chunks if c["document_id"] != d["id"]]
        return True

    def versions_as_of(self, company_id, as_of_iso, document_ids=None):
        best = {}
        for v in self.versions:
            if (v["company_id"] == company_id and v["status"] != "failed" and v["created_at"] <= as_of_iso
                    and (not v["superseded_at"] or v["superseded_at"] > as_of_iso)
                    and (not document_ids or v["document_id"] in document_ids)):
                if v["document_id"] not in best or v["version"] > best[v["document_id"]]["version"]:
                    best[v["document_id"]] = v
        return list(best.values())

    def search_versions(self, company_id, version_ids, embedding, query, embed_space, *, limit):
        words = set(query.lower().split())
        hits = [c for c in self.chunks if c["company_id"] == company_id and c["version_id"] in version_ids
                and words & set(c["content"].lower().replace(",", " ").replace(".", " ").split())]
        return [{"chunk_id": c["id"], "document_id": c["document_id"], "version": c["version"],
                 "ordinal": c["ordinal"], "section": c["section"], "content": c["content"],
                 "dense_rank": None, "sparse_rank": i + 1, "score": 1.0 / (61 + i)}
                for i, c in enumerate(hits)][:limit]

    def unembedded(self, limit):
        return [c for c in self.chunks if c["embedding"] is None][:limit]

    def set_embedding(self, company_id, chunk_id, embedding, embed_space):
        c = next(c for c in self.chunks if c["id"] == chunk_id)
        c.update(embedding=embedding, embed_space=embed_space)

    def hybrid_search(self, company_id, embedding, query, embed_space, *, limit, document_ids):
        words = set(query.lower().split())
        hits = [c for c in self.chunks if c["company_id"] == company_id and c["is_current"]
                and words & set(c["content"].lower().replace(",", " ").replace(".", " ").split())]
        return [{"chunk_id": c["id"], "document_id": c["document_id"], "version": c["version"],
                 "ordinal": c["ordinal"], "section": c["section"], "content": c["content"],
                 "dense_rank": None, "sparse_rank": i + 1, "score": 1.0 / (61 + i)}
                for i, c in enumerate(hits)][:limit]

    def documents(self, company_id, ids):
        return {d["id"]: d for d in self.docs if d["id"] in ids}

    def current(self, document_id):
        return [c for c in self.chunks if c["document_id"] == document_id and c["is_current"]]


@pytest.fixture
def embeds(monkeypatch):
    """Count what is sent to the embedding provider; `fail` makes it rate-limited."""
    state = {"sent": 0, "fail": False}

    def fake(texts):
        state["sent"] += len(texts)
        return [None if state["fail"] else [0.1] * 4 for _ in texts]

    monkeypatch.setattr(ingest, "embed_texts", fake)
    return state


C = "company-1"


# ── Versioned ingestion ────────────────────────────────────────────────────────

def test_an_identical_reupload_is_not_a_new_version(embeds):
    s = FakeStore()
    first = ingest.ingest_text(C, "upload:pricing.pdf", "pricing.pdf", DOC, store=s)
    again = ingest.ingest_text(C, "upload:pricing.pdf", "pricing.pdf", DOC, store=s)
    assert first["version"] == 1 and again["status"] == "unchanged"
    assert len(s.versions) == 1


def test_an_edit_is_a_new_version_that_reuses_unchanged_embeddings(embeds):
    s = FakeStore()
    ingest.ingest_text(C, "upload:pricing.pdf", "pricing.pdf", DOC, store=s)
    sent_v1 = embeds["sent"]
    edited = DOC.replace("14 days", "30 days")
    out = ingest.ingest_text(C, "upload:pricing.pdf", "pricing.pdf", edited, store=s)
    assert out["version"] == 2
    assert embeds["sent"] - sent_v1 == 1          # only the changed piece was embedded
    assert out["reused"] == out["chunks"] - 1
    doc_id = out["document_id"]
    current = s.current(doc_id)
    assert {c["version"] for c in current} == {2}  # only the new version is searchable
    assert any("30 days" in c["content"] for c in current)
    assert len([c for c in s.chunks if c["version"] == 1]) > 0   # history is kept


def test_a_rate_limited_upload_is_searchable_now_and_embedded_later(embeds):
    s = FakeStore()
    embeds["fail"] = True
    out = ingest.ingest_text(C, "upload:policy.docx", "policy.docx", DOC, store=s)
    assert out["pending"] == out["chunks"] and out["status"] == "created"
    assert retrieval.search(C, "refunds", store=s, k=3)       # found by its words
    embeds["fail"] = False
    assert ingest.embed_pending(store=s) == out["chunks"]
    assert not s.unembedded(100)


def test_a_failed_update_leaves_the_previous_version_current(embeds, monkeypatch):
    s = FakeStore()
    first = ingest.ingest_text(C, "upload:pricing.pdf", "pricing.pdf", DOC, store=s)
    monkeypatch.setattr(s, "insert_chunks", lambda rows: (_ for _ in ()).throw(RuntimeError("db down")))
    with pytest.raises(RuntimeError):
        ingest.ingest_text(C, "upload:pricing.pdf", "pricing.pdf", DOC + "\nNew line.", store=s)
    assert {c["version"] for c in s.current(first["document_id"])} == {1}
    assert s.latest_version(first["document_id"])["status"] == "failed"


# ── Retrieval, rerank and citations ────────────────────────────────────────────

def test_results_cite_document_version_and_section(embeds, monkeypatch):
    s = FakeStore()
    ingest.ingest_text(C, "upload:pricing.pdf", "pricing.pdf", DOC, store=s)
    monkeypatch.setattr(retrieval, "embed_text", lambda q: None)
    hits = retrieval.search(C, "enterprise SSO", store=s, k=2)
    assert hits[0]["citation"] == "pricing.pdf (v1) > Pricing > Enterprise"
    assert "words" in hits[0]["matched_by"]


def test_another_companys_documents_are_never_returned(embeds):
    s = FakeStore()
    ingest.ingest_text("other-co", "upload:secret.pdf", "secret.pdf", DOC, store=s)
    assert retrieval.search(C, "enterprise SSO", store=s) == []


def test_without_a_reranker_key_the_hybrid_order_stands(monkeypatch):
    monkeypatch.delenv("COHERE_API_KEY", raising=False)
    cands = [{"content": "a"}, {"content": "b"}, {"content": "c"}]
    assert rerank.rerank("q", cands, 2) == cands[:2]


def test_the_reranker_reorders_and_a_failure_falls_back(monkeypatch):
    monkeypatch.setenv("COHERE_API_KEY", "k")
    cands = [{"content": "a"}, {"content": "b"}, {"content": "c"}]

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"results": [{"index": 2, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.4}]}

    class Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):
            return Resp()

    monkeypatch.setattr(rerank.httpx, "Client", Client)
    out = rerank.rerank("q", cands, 2)
    assert [c["content"] for c in out] == ["c", "a"] and out[0]["rerank_score"] == 0.9

    class Broken(Client):
        def post(self, *a, **k):
            raise RuntimeError("cohere down")

    monkeypatch.setattr(rerank.httpx, "Client", Broken)
    assert rerank.rerank("q", cands, 2) == cands[:2]


# ── Alex reaches it ────────────────────────────────────────────────────────────

def test_alex_recall_documents_reaches_the_document_search():
    from app.agents.ceo.agent import CeoAgent
    assert CeoAgent._FAMILIES["recall"]["targets"]["documents"] == "search_documents"
    from app.agents.ceo.tools import TOOLS
    names = {t["function"]["name"] for t in TOOLS}
    recall = next(t for t in TOOLS if t["function"]["name"] == "recall")
    assert "documents" in recall["function"]["parameters"]["properties"]["kind"]["enum"]
    # Offered through recall only, not as a second, competing menu entry.
    assert "search_documents" not in names



# ── Deletion, retention, history ───────────────────────────────────────────────

def test_deleting_a_document_removes_every_version_of_its_text(embeds):
    s = FakeStore()
    ingest.ingest_text(C, "upload:pricing.pdf", "pricing.pdf", DOC, store=s)
    ingest.ingest_text(C, "upload:pricing.pdf", "pricing.pdf", DOC.replace("14 days", "30 days"), store=s)
    assert s.delete_document(C, "upload:pricing.pdf")
    assert s.chunks == [] and s.versions == [] and s.docs == []


def test_only_the_newest_versions_keep_their_text(embeds, monkeypatch):
    monkeypatch.setattr(ingest, "KEEP_VERSIONS", 2)
    s = FakeStore()
    for days in (10, 20, 30, 40):
        ingest.ingest_text(C, "upload:p.pdf", "p.pdf", DOC.replace("14 days", f"{days} days"), store=s)
    assert sorted(v["version"] for v in s.versions) == [3, 4]
    assert {c["version"] for c in s.chunks} == {3, 4}


def test_a_failed_version_leaves_no_text_behind(embeds, monkeypatch):
    s = FakeStore()
    ingest.ingest_text(C, "upload:p.pdf", "p.pdf", DOC, store=s)
    real_activate = s.activate
    monkeypatch.setattr(s, "activate", lambda *a: (_ for _ in ()).throw(RuntimeError("db down")))
    with pytest.raises(RuntimeError):
        ingest.ingest_text(C, "upload:p.pdf", "p.pdf", DOC + "\nMore.", store=s)
    failed = s.latest_version(s.docs[0]["id"])
    assert failed["status"] == "failed"
    assert not [c for c in s.chunks if c["version_id"] == failed["id"]]


def test_as_of_reads_the_document_as_it_was_then(embeds, monkeypatch):
    monkeypatch.setattr(retrieval, "embed_text", lambda q: None)
    s = FakeStore()
    ingest.ingest_text(C, "upload:p.pdf", "p.pdf", DOC, store=s)                       # v1: 14 days
    between = s.now()
    ingest.ingest_text(C, "upload:p.pdf", "p.pdf", DOC.replace("14 days", "30 days"), store=s)  # v2
    now_hits = retrieval.search(C, "refunds days", store=s, k=1)
    then_hits = retrieval.search(C, "refunds days", store=s, k=1, as_of=between)
    assert "30 days" in now_hits[0]["content"] and "(v2)" in now_hits[0]["citation"]
    assert "14 days" in then_hits[0]["content"] and "(v1)" in then_hits[0]["citation"]


def test_a_documents_page_upload_is_indexed_and_unreadable_files_are_skipped(monkeypatch):
    from app.services.object_storage import object_store
    calls = []
    monkeypatch.setattr(object_store, "get_bytes", lambda key: b"# Policy\n\nRefunds within 14 days.")
    monkeypatch.setattr(ingest, "ingest_text", lambda *a, **k: calls.append((a, k)) or {"status": "created"})
    assert ingest.index_stored_file(C, "f1", "policy.md", "k/policy.md", size_bytes=40)["status"] == "created"
    assert calls[0][0][1] == "file:f1"
    assert ingest.index_stored_file(C, "f2", "photo.png", "k/photo.png") is None
    assert ingest.index_stored_file(C, "f3", "huge.pdf", "k/huge.pdf", size_bytes=10**9) is None
    assert len(calls) == 1
