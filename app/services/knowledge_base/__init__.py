"""A company's documents: versioned, chunked, searched by meaning and words, reranked, cited.

ingest.ingest_text   - add or update a document (a re-upload is a new version)
ingest.embed_pending - fill in vectors the provider could not give at upload time
retrieval.search     - hybrid search + rerank, with citations
store                - the only file that knows the tables (migration 150)
"""
