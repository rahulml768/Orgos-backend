

create table if not exists kb_documents (
  id               uuid primary key default gen_random_uuid(),
  company_id       uuid not null references companies(id) on delete cascade,
  source_key       text not null,              -- stable identity: same key = new version
  title            text not null,
  mime             text,
  current_version  int,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  deleted_at       timestamptz,
  unique (company_id, source_key)
);

create table if not exists kb_document_versions (
  id            uuid primary key default gen_random_uuid(),
  document_id   uuid not null references kb_documents(id) on delete cascade,
  company_id    uuid not null references companies(id) on delete cascade,
  version       int not null,
  content_hash  text not null,                 -- an identical re-upload is not a new version
  char_count    int not null default 0,
  chunk_count   int not null default 0,
  status        text not null default 'processing'
                check (status in ('processing', 'ready', 'failed')),
  error         text,
  created_by    text,
  created_at    timestamptz not null default now(),
  superseded_at timestamptz,
  unique (document_id, version)
);
create index if not exists kb_versions_document on kb_document_versions (document_id, version desc);

create table if not exists kb_chunks (
  id            uuid not null default gen_random_uuid(),
  company_id    uuid not null,
  document_id   uuid not null,
  version_id    uuid not null,
  version       int not null,
  ordinal       int not null,                  -- position in the version, for citations
  section       text,                          -- heading path the piece sits under
  content       text not null,
  content_hash  text not null,                 -- unchanged pieces reuse their embedding
  token_count   int not null default 0,
  embedding     vector(1536),                  -- null until embedded; sparse search still works
  embed_space   text,                          -- which model made the vector
  is_current    boolean not null default false,
  created_at    timestamptz not null default now(),
  fts           tsvector generated always as
                (to_tsvector('simple', coalesce(section, '') || ' ' || content)) stored,
  primary key (company_id, id)
) partition by hash (company_id);

do $$
begin
  for i in 0..15 loop
    execute format(
      'create table if not exists kb_chunks_p%s partition of kb_chunks for values with (modulus 16, remainder %s)',
      i, i);
  end loop;
end $$;

-- Dense: only current pieces that have a vector are ever searched.
create index if not exists kb_chunks_embedding on kb_chunks
  using hnsw (embedding vector_cosine_ops) where is_current and embedding is not null;
-- Sparse: words, in any language ('simple' does no English-only stemming).
create index if not exists kb_chunks_fts on kb_chunks using gin (fts) where is_current;
create index if not exists kb_chunks_version on kb_chunks (company_id, version_id, ordinal);
create index if not exists kb_chunks_hash on kb_chunks (company_id, document_id, content_hash);
create index if not exists kb_chunks_unembedded on kb_chunks (company_id, created_at)
  where embedding is null;

alter table kb_documents         enable row level security;
alter table kb_document_versions enable row level security;
alter table kb_chunks            enable row level security;


-- Make one version current, atomically: searches see the old version until the new one is
-- complete, then only the new one. Never half of each.
create or replace function kb_activate_version(p_version_id uuid)
returns void
language plpgsql
as $$
declare
  v record;
begin
  select id, document_id, company_id, version into v
    from kb_document_versions where id = p_version_id for update;
  if not found then
    raise exception 'kb version % not found', p_version_id;
  end if;

  update kb_chunks set is_current = (version_id = v.id)
   where company_id = v.company_id and document_id = v.document_id
     and (is_current or version_id = v.id);

  update kb_document_versions set superseded_at = now()
   where document_id = v.document_id and id <> v.id and superseded_at is null;

  update kb_document_versions set status = 'ready', error = null where id = v.id;

  update kb_documents set current_version = v.version, updated_at = now(), deleted_at = null
   where id = v.document_id;
end $$;


-- Hybrid retrieval: dense (cosine) and sparse (full-text) candidates for one company,
-- fused by Reciprocal Rank Fusion. A null embedding runs sparse only; an empty query
-- text runs dense only. Reranking happens in the application, on what this returns.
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
