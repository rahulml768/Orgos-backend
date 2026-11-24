-- Keyword half of the hybrid search matches ANY of the question's words (OR), ranked by
-- how many it has, instead of requiring all of them (AND), which matched nothing for
-- questions asked as sentences. Run once in the Supabase SQL editor (after 151).

create or replace function kb_hybrid_search(
  p_company_id      uuid,
  p_query_embedding vector(1536),
  p_query           text,
  p_embed_space     text,
  p_dense_k         int default 50,
  p_sparse_k        int default 50,
  p_rrf_k           int default 60,
  p_limit           int default 50,
  p_document_ids    uuid[] default null
)
returns table (
  chunk_id     uuid,
  document_id  uuid,
  version      int,
  ordinal      int,
  section      text,
  content      text,
  dense_rank   int,
  sparse_rank  int,
  score        double precision
)
language plpgsql
as $$
begin
  -- pgvector >= 0.8: keep scanning the HNSW graph until enough rows pass the filters,
  -- so a small company is not starved by a large one. A no-op setting on older versions.
  perform set_config('hnsw.iterative_scan', 'relaxed_order', true);

  return query
  with dense as (
    select c.id, row_number() over (order by c.embedding <=> p_query_embedding)::int as r
      from kb_chunks c
     where p_query_embedding is not null
       and c.company_id = p_company_id and c.is_current and c.embedding is not null
       and c.embed_space = p_embed_space
       and (p_document_ids is null or c.document_id = any(p_document_ids))
     order by c.embedding <=> p_query_embedding
     limit p_dense_k
  ),
  -- Any of the question's words, not all of them: a question asked in a sentence ("how
  -- many seats does the plan include") never has every word in one piece, so an AND query
  -- matched nothing. ts_rank_cd still puts the piece with the most of them first. Words of
  -- one or two letters (the, ka, se) would match everything and are left out.
  terms as (
    select string_agg(quote_literal(l), ' | ') as expr
      from unnest(tsvector_to_array(to_tsvector('simple', coalesce(p_query, '')))) as l
     where length(l) > 2
  ),
  q as (
    select case when t.expr is null then null
                else to_tsquery('simple', t.expr) end as tsq
      from terms t
  ),
  sparse as (
    select c.id, row_number() over (order by ts_rank_cd(c.fts, q.tsq) desc)::int as r
      from kb_chunks c, q
     where q.tsq is not null
       and c.company_id = p_company_id and c.is_current and c.fts @@ q.tsq
       and (p_document_ids is null or c.document_id = any(p_document_ids))
     order by ts_rank_cd(c.fts, q.tsq) desc
     limit p_sparse_k
  ),
  fused as (
    select coalesce(d.id, s.id) as id, d.r as dr, s.r as sr,
           (coalesce(1.0 / (p_rrf_k + d.r), 0) + coalesce(1.0 / (p_rrf_k + s.r), 0))::double precision as score
      from dense d full outer join sparse s on d.id = s.id
  )
  select c.id, c.document_id, c.version, c.ordinal, c.section, c.content, f.dr, f.sr, f.score
    from fused f join kb_chunks c on c.id = f.id and c.company_id = p_company_id
   order by f.score desc
   limit p_limit;
end $$;
