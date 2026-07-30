-- =====================================================================
-- MIGRATION 057 — KNOWLEDGE GRAPH
-- Run in the Supabase SQL Editor after migration 056.
-- =====================================================================
--
-- Semantic and structured memory can recall a fact, but not the CONNECTIONS
-- between facts — "which clients did we do SEO for and how did it go", "show
-- everything tied to NCA". That needs a graph: entities (a client, a person, a
-- competitor, a deliverable, a decision, a goal…) and the relationships between
-- them.d
--
-- Deliberately graph-in-Postgres, not a new datastore: two tables + recursion is
-- enough at this scale, and it reuses the pgvector setup already here. Nothing
-- about the entity/relationship TYPES is hardcoded — `type` and `relation` are
-- free text the model assigns, so the graph grows to fit whatever the company is,
-- with no schema change. Entity resolution (is this "NCA" the same as the
-- "NCA Excavating" we already know?) is by embedding + name, so the graph
-- de-duplicates itself instead of splintering.
-- =====================================================================

create table if not exists graph_entities (
    id            uuid primary key default gen_random_uuid(),
    company_id    uuid not null references companies(id) on delete cascade,
    type          text not null,                 -- model-assigned: company/person/competitor/deliverable/goal/decision/product/…
    name          text not null,                 -- canonical name
    aliases       text[] not null default '{}',  -- other names seen for the same thing
    attributes    jsonb  not null default '{}',  -- accumulated facts about it
    mention_count int    not null default 1,     -- how often it's come up (salience)
    embedding     vector(1536),                  -- for resolution / semantic lookup
    created_at    timestamptz not null default now(),
    updated_at    timestamptz not null default now()
);

create index if not exists idx_graph_entities_company on graph_entities(company_id, type);
create index if not exists idx_graph_entities_name on graph_entities(company_id, lower(name));
create index if not exists idx_graph_entities_embedding on graph_entities
    using ivfflat (embedding vector_cosine_ops) with (lists = 100);

create table if not exists graph_edges (
    id            uuid primary key default gen_random_uuid(),
    company_id    uuid not null references companies(id) on delete cascade,
    src_id        uuid not null references graph_entities(id) on delete cascade,
    relation      text not null,                 -- model-assigned verb: is_client_of / wrote / competes_with / owns / depends_on / …
    dst_id        uuid not null references graph_entities(id) on delete cascade,
    attributes    jsonb  not null default '{}',  -- context (when, note)
    weight        int    not null default 1,     -- times this relationship has been observed
    source        text,                          -- where it came from (conversation / deliverable / decision)
    created_at    timestamptz not null default now(),
    updated_at    timestamptz not null default now(),
    -- One edge per (src, relation, dst): re-observing it bumps the weight, never duplicates.
    unique (company_id, src_id, relation, dst_id)
);

create index if not exists idx_graph_edges_src on graph_edges(company_id, src_id);
create index if not exists idx_graph_edges_dst on graph_edges(company_id, dst_id);

-- Cosine resolution over entities: given a candidate name's embedding, find the
-- existing entity it most likely IS, so extraction merges instead of duplicating.
create or replace function match_entities(
    p_company_id      uuid,
    p_query_embedding vector(1536),
    p_match_count     int   default 5,
    p_min_similarity  float default 0.6
)
returns table (
    id            uuid,
    type          text,
    name          text,
    aliases       text[],
    similarity    float
) as $$
    select
        e.id, e.type, e.name, e.aliases,
        (1 - (e.embedding <=> p_query_embedding))::float as similarity
    from graph_entities e
    where e.company_id = p_company_id
      and e.embedding is not null
      and (1 - (e.embedding <=> p_query_embedding)) > p_min_similarity
    order by e.embedding <=> p_query_embedding
    limit p_match_count;
$$ language sql stable;
