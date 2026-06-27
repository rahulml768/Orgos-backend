-- =====================================
-- PGVECTOR EXTENSION
-- Enable "vector" in Supabase Dashboard → Database → Extensions first.
-- =====================================

create extension if not exists vector;

-- =====================================
-- MEMORIES — vector + metadata columns
-- =====================================

alter table memories
    add column if not exists embedding      vector(1536),
    add column if not exists agent_id       text,
    add column if not exists compression_level text not null default 'hot',
    add column if not exists relevance_score   float        default 1.0,
    add column if not exists status            text not null default 'active',
    add column if not exists permanent         boolean      default false,
    add column if not exists source            text         default 'automatic',
    add column if not exists user_note         text,
    add column if not exists verified          boolean      default true,
    add column if not exists period_start      timestamptz,
    add column if not exists period_end        timestamptz;

-- =====================================
-- INDEXES
-- =====================================

-- NOTE: IVFFlat with (lists = 100) FAILS on an empty table:
--   "ivfflat index cannot have more lists than rows"
-- Use HNSW instead — works on empty tables (Supabase pgvector 0.5+).
-- Rebuild with IVFFlat later if you have 1000+ embedded rows and want it.

create index if not exists idx_memories_embedding
    on memories using hnsw (embedding vector_cosine_ops);

-- Lifecycle queries (hot/warm/cold compression, status filtering)
create index if not exists idx_memories_lifecycle
    on memories (company_id, status, compression_level, created_at);

-- Relevance-ranked retrieval
create index if not exists idx_memories_relevance
    on memories (company_id, relevance_score desc, status);
