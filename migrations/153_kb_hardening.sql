-- Knowledge base hardening. Run once in the Supabase SQL editor (after 152).
--
-- 1. Text goes when its document goes. kb_chunks had no foreign keys, so deleting a document
--    or a company left every piece of its text behind. Orphans are removed first, then the
--    keys are added with ON DELETE CASCADE.
-- 2. Only the backend may run the search and activation functions. Supabase grants EXECUTE on
--    public functions to anon/authenticated by default; row security made those calls return
--    nothing, but that was the only wall.
-- 3. Dense search really returns up to p_dense_k rows (hnsw.ef_search).
-- 4. Reading an older version: kb_search_versions searches the pieces of named versions,
--    which is how "what did the pricing sheet say last month" is answered.

delete from kb_chunks c
 where not exists (select 1 from kb_documents d where d.id = c.document_id)
    or not exists (select 1 from kb_document_versions v where v.id = c.version_id);

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'kb_chunks_document_fk') then
    alter table kb_chunks add constraint kb_chunks_document_fk
      foreign key (document_id) references kb_documents(id) on delete cascade;
  end if;
  if not exists (select 1 from pg_constraint where conname = 'kb_chunks_version_fk') then
    alter table kb_chunks add constraint kb_chunks_version_fk
      foreign key (version_id) references kb_document_versions(id) on delete cascade;
  end if;
end $$;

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
  -- The graph search returns at most ef_search rows (default 40); we ask for up to
  -- p_dense_k (50), so the default silently capped every dense result list.
  perform set_config('hnsw.ef_search', greatest(100, p_dense_k * 2)::text, true);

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


create or replace function kb_search_versions(
  p_company_id      uuid,
  p_version_ids     uuid[],
  p_query_embedding vector(1536),
  p_query           text,
  p_embed_space     text,
  p_rrf_k           int default 60,
  p_limit           int default 50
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
  -- Named versions are a handful of documents' pieces, so this scans them directly instead
  -- of using the current-version indexes.
  return query
  with pool as (
    select c.* from kb_chunks c
     where c.company_id = p_company_id and c.version_id = any(p_version_ids)
  ),
  dense as (
    select p.id, row_number() over (order by p.embedding <=> p_query_embedding)::int as r
      from pool p
     where p_query_embedding is not null and p.embedding is not null
       and p.embed_space = p_embed_space
     order by p.embedding <=> p_query_embedding
     limit 50
  ),
  terms as (
    select string_agg(quote_literal(l), ' | ') as expr
      from unnest(tsvector_to_array(to_tsvector('simple', coalesce(p_query, '')))) as l
     where length(l) > 2
  ),
  q as (
    select case when t.expr is null then null else to_tsquery('simple', t.expr) end as tsq
      from terms t
  ),
  sparse as (
    select p.id, row_number() over (order by ts_rank_cd(p.fts, q.tsq) desc)::int as r
      from pool p, q
     where q.tsq is not null and p.fts @@ q.tsq
     order by ts_rank_cd(p.fts, q.tsq) desc
     limit 50
  ),
  fused as (
    select coalesce(d.id, s.id) as id, d.r as dr, s.r as sr,
           (coalesce(1.0 / (p_rrf_k + d.r), 0) + coalesce(1.0 / (p_rrf_k + s.r), 0))::double precision as score
      from dense d full outer join sparse s on d.id = s.id
  )
  select p.id, p.document_id, p.version, p.ordinal, p.section, p.content, f.dr, f.sr, f.score
    from fused f join pool p on p.id = f.id
   order by f.score desc
   limit p_limit;
end $$;


revoke execute on function kb_activate_version(uuid) from public, anon, authenticated;
revoke execute on function kb_hybrid_search(uuid, vector, text, text, int, int, int, int, uuid[])
  from public, anon, authenticated;
revoke execute on function kb_search_versions(uuid, uuid[], vector, text, text, int, int)
  from public, anon, authenticated;
grant execute on function kb_activate_version(uuid) to service_role;
grant execute on function kb_hybrid_search(uuid, vector, text, text, int, int, int, int, uuid[]) to service_role;
grant execute on function kb_search_versions(uuid, uuid[], vector, text, text, int, int) to service_role;
