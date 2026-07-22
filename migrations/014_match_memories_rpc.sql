
-- =====================================================================
-- MIGRATION 014 - SIMPLE SEMANTIC SEARCH RPC
-- Run in Supabase SQL Editor after migration 013.
-- =====================================================================
--
-- Why: migration 013's search_memories() has strict gates
--   (verified = true, confidence >= 0.5, similarity > 0.65) that
--   freshly-saved agent memories don't satisfy, so it returns nothing.
--
-- This RPC does pure cosine-similarity recall over any memory that has
-- an embedding - that's the "dynamic" semantic search the CEO agent uses.
-- =====================================================================

create or replace function match_memories(
    p_company_id        uuid,
    p_query_embedding   vector(1536),
    p_match_count       int   default 5,
    p_min_similarity    float default 0.55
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
      and m.embedding is not null
      and coalesce(m.status, 'active') = 'active'
      and (1 - (m.embedding <=> p_query_embedding)) > p_min_similarity
    order by m.embedding <=> p_query_embedding
    limit p_match_count;
$$ language sql stable;
