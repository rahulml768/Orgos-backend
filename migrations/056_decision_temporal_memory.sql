-- =====================================================================
-- MIGRATION 056 — DECISION MEMORY + TEMPORAL MEMORY
-- Run in the Supabase SQL Editor after migration 055.
-- =====================================================================
--
-- Two capabilities Alex's personality already claims but can't truly do yet,
-- because both were only ever *prompted* (the model guessed from a short window):
--
--   DECISIONS  — a durable record of consequential choices: what was chosen, why,
--                what was passed over, and later whether it worked. So a future
--                turn can say "we decided X because Y" and never re-propose a
--                path the founder already rejected.
--
--   TEMPORAL   — a dated timeline of facts and events, so "how did Mindra's
--                pricing change", "what did we believe in March", and "this is
--                the third ICP ask in two weeks" are answered from real history,
--                not invented.
--
-- Both are vector-searchable (embedding + a match RPC that mirrors
-- match_memories), so recall is by MEANING — no keyword lists, no fixed
-- taxonomy. What counts as a decision or an observation is the model's
-- judgement at write time, never a hardcoded rule.
-- =====================================================================

-- ── Decisions ────────────────────────────────────────────────────────────────

create table if not exists decisions (
    id            uuid primary key default gen_random_uuid(),
    company_id    uuid not null references companies(id) on delete cascade,
    department_id uuid references departments(id) on delete set null,
    summary       text not null,                    -- short headline of the choice
    decision      text not null,                    -- what was chosen
    rationale     text,                             -- why
    alternatives  jsonb not null default '[]',      -- [{option, why_not}] passed over
    -- 'active' = current direction; 'reversed' = later undone; 'superseded' = replaced
    -- by a newer decision. All three stay searchable — a reversed decision is exactly
    -- the thing you must remember, so it is never deleted or hidden from recall.
    status        text not null default 'active',
    outcome       text,                             -- filled in later, once it plays out
    outcome_at    timestamptz,
    decided_by    text,                             -- actor (founder / Alex / a team)
    embedding     vector(1536),
    created_at    timestamptz not null default now(),
    updated_at    timestamptz not null default now()
);

create index if not exists idx_decisions_company on decisions(company_id, created_at desc);
create index if not exists idx_decisions_status on decisions(company_id, status);
create index if not exists idx_decisions_embedding on decisions
    using ivfflat (embedding vector_cosine_ops) with (lists = 100);

-- ── Temporal observations ─────────────────────────────────────────────────────

create table if not exists temporal_observations (
    id            uuid primary key default gen_random_uuid(),
    company_id    uuid not null references companies(id) on delete cascade,
    department_id uuid references departments(id) on delete set null,
    subject       text not null,          -- the "what" (model-written canonical phrase)
    detail        text not null,          -- the state as-of-then, or what happened
    -- 'fact'  = a state that can later change (a price, a stance, a metric).
    -- 'event' = something that happened at a point (an ask, a launch, a rejection).
    -- A tag for reading, not a gate: nothing branches on it beyond how it's shown.
    kind          text not null default 'fact',
    observed_at   timestamptz not null default now(),  -- when it was TRUE / happened
    source        text,                                -- where it came from
    embedding     vector(1536),
    created_at    timestamptz not null default now()
);

create index if not exists idx_temporal_company on temporal_observations(company_id, observed_at desc);
create index if not exists idx_temporal_embedding on temporal_observations
    using ivfflat (embedding vector_cosine_ops) with (lists = 100);

-- ── Match RPCs (cosine recall, mirroring match_memories) ──────────────────────

create or replace function match_decisions(
    p_company_id      uuid,
    p_query_embedding vector(1536),
    p_match_count     int   default 5,
    p_min_similarity  float default 0.55
)
returns table (
    id            uuid,
    summary       text,
    decision      text,
    rationale     text,
    alternatives  jsonb,
    status        text,
    outcome       text,
    decided_by    text,
    similarity    float,
    created_at    timestamptz
) as $$
    select
        d.id, d.summary, d.decision, d.rationale, d.alternatives, d.status,
        d.outcome, d.decided_by,
        (1 - (d.embedding <=> p_query_embedding))::float as similarity,
        d.created_at
    from decisions d
    where d.company_id = p_company_id
      and d.embedding is not null
      and (1 - (d.embedding <=> p_query_embedding)) > p_min_similarity
    order by d.embedding <=> p_query_embedding
    limit p_match_count;
$$ language sql stable;

create or replace function match_observations(
    p_company_id      uuid,
    p_query_embedding vector(1536),
    p_match_count     int   default 20,
    p_min_similarity  float default 0.5
)
returns table (
    id            uuid,
    subject       text,
    detail        text,
    kind          text,
    observed_at   timestamptz,
    source        text,
    similarity    float,
    created_at    timestamptz
) as $$
    select
        o.id, o.subject, o.detail, o.kind, o.observed_at, o.source,
        (1 - (o.embedding <=> p_query_embedding))::float as similarity,
        o.created_at
    from temporal_observations o
    where o.company_id = p_company_id
      and o.embedding is not null
      and (1 - (o.embedding <=> p_query_embedding)) > p_min_similarity
    order by o.embedding <=> p_query_embedding
    limit p_match_count;
$$ language sql stable;
