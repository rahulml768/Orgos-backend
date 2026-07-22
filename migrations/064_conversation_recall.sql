-- =====================================================================
-- MIGRATION 064 - TYPE-SCOPED SEMANTIC RECALL
-- Run in Supabase SQL Editor after migration 063.
-- =====================================================================
--
-- Why: match_memories (014) ranks across EVERY memory a company has. That is
-- right for "what do we know about X", but wrong when the question is "which
-- past CONVERSATION was about X" - conversation summaries are a handful of rows
-- competing with thousands of facts, so the ones you want never reach the top N.
--
-- Same cosine recall, scoped to a memory_type. Nothing else changes.
--
-- Safe to skip: MemoryRepository.search_by_type falls back to over-fetching via
-- match_memories and filtering in Python when this function is absent. Recall is
-- simply weaker until this is applied.
-- =====================================================================

create or replace function match_memories_by_type(
    p_company_id        uuid,
    p_query_embedding   vector(1536),
    p_memory_type       text,
    p_match_count       int   default 5,
    p_min_similarity    float default 0.45
)
returns table (
    id            uuid,
    content       text,
    memory_type   text,
    similarity    float,
    created_at    timestamptz
) as $$
    select
        m.id,
        m.content,
        m.memory_type,
        (1 - (m.embedding <=> p_query_embedding))::float as similarity,
        m.created_at
    from memories m
    where m.company_id   = p_company_id
      and m.memory_type  = p_memory_type
      and m.embedding is not null
      and coalesce(m.status, 'active') = 'active'
      and (1 - (m.embedding <=> p_query_embedding)) > p_min_similarity
    order by m.embedding <=> p_query_embedding
    limit p_match_count;
$$ language sql stable;
