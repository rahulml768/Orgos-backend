-- =====================================================================
-- MIGRATION 013 — COMPLETE MEMORY SYSTEM
-- Run in Supabase SQL Editor after migrations 001–012
-- =====================================================================
--
-- What this does:
--   - Extends memories table with 30+ new columns
--   - Creates 10 new tables (summaries, connections, tags, etc.)
--   - Creates 9 lifecycle + search functions
--   - Creates 5 triggers
--   - Enables RLS on all memory tables
--
-- NOTE: auth.users references REMOVED — project uses Clerk (users_profile)
--       Backend uses service_role key — RLS is bypassed from backend.
--       is_company_member() returns true as placeholder for now.
-- =====================================================================


-- ─── EXTENSIONS (idempotent) ──────────────────────────────────────────
create extension if not exists vector;
create extension if not exists pgcrypto;


-- =====================================================================
-- 1. EXTEND memories TABLE
-- =====================================================================
-- Base columns already exist:
--   id, company_id, department_id, memory_type, title, content,
--   created_by, created_at
-- Migration 006 already added:
--   embedding, agent_id, compression_level, relevance_score,
--   status, permanent, source, user_note, verified,
--   period_start, period_end
-- This migration adds everything else:

alter table memories
    add column if not exists memory_category        text default 'episodic',
    add column if not exists confidence_score       float default 0.70,
    add column if not exists confidence_reason      text,
    add column if not exists verification_sources   text[],
    add column if not exists times_referenced       int default 0,
    add column if not exists last_referenced_at     timestamptz,
    add column if not exists importance_score       float default 0.5,
    add column if not exists summary_level          text,
    add column if not exists parent_memory_id       uuid,
    add column if not exists trigger_keywords       text[],
    add column if not exists session_id             text,
    add column if not exists expires_at             timestamptz,
    add column if not exists has_contradiction      boolean default false,
    add column if not exists contradiction_with     uuid,
    add column if not exists privacy_level          text default 'public',
    add column if not exists decision_id            uuid,
    add column if not exists outcome_tracked        boolean default false,
    add column if not exists source_url             text,
    add column if not exists language               text default 'en',
    add column if not exists tags                   text[],
    add column if not exists user_note              text;


-- ─── INDEXES on memories ─────────────────────────────────────────────
-- Note: idx_memories_embedding, idx_memories_lifecycle, idx_memories_relevance
-- already exist from migration 006 — IF NOT EXISTS handles duplicates safely.

create index if not exists idx_memories_embedding
    on memories using hnsw (embedding vector_cosine_ops);

create index if not exists idx_memories_lifecycle
    on memories (company_id, status, compression_level, created_at);

create index if not exists idx_memories_relevance
    on memories (company_id, relevance_score desc, status);

create index if not exists idx_memories_importance
    on memories (company_id, importance_score desc, status);

create index if not exists idx_memories_agent
    on memories (company_id, department_id, agent_id, status)
    where agent_id is not null;

create index if not exists idx_memories_category
    on memories (company_id, memory_category, status);

create index if not exists idx_memories_permanent
    on memories (company_id, permanent, status)
    where permanent = true;

create index if not exists idx_memories_referenced
    on memories (company_id, times_referenced desc, status);

create index if not exists idx_memories_session
    on memories (company_id, session_id, created_at)
    where session_id is not null;

create index if not exists idx_memories_privacy
    on memories (company_id, privacy_level, status);

create index if not exists idx_memories_expiry
    on memories (expires_at)
    where expires_at is not null;

create index if not exists idx_memories_tags
    on memories using gin (tags);

create index if not exists idx_memories_trigger_keywords
    on memories using gin (trigger_keywords);


-- ─── INDEXES on memory_lifecycle_log (already exists from 008) ───────
create index if not exists idx_memory_lifecycle_log_company_id
    on memory_lifecycle_log(company_id);

create index if not exists idx_memory_lifecycle_log_ran_at
    on memory_lifecycle_log(ran_at);


-- =====================================================================
-- 2. MEMORY SUMMARIES
-- =====================================================================
create table if not exists memory_summaries (
    id                  uuid primary key default gen_random_uuid(),
    company_id          uuid not null references companies(id) on delete cascade,
    department_id       uuid references departments(id) on delete set null,
    agent_id            text,
    summary_level       text not null,          -- weekly / monthly / quarterly / annual
    period_start        date not null,
    period_end          date not null,
    title               text,
    summary             text not null,
    key_learnings       text[],
    key_decisions       text[],
    key_metrics         jsonb,
    embedding           vector(1536),
    memories_included   int default 0,
    confidence_score    float default 0.85,
    created_at          timestamptz default now()
);

create index if not exists idx_summaries_company
    on memory_summaries (company_id, summary_level, period_end desc);

create index if not exists idx_summaries_dept
    on memory_summaries (company_id, department_id, summary_level);

create index if not exists idx_summaries_embedding
    on memory_summaries using hnsw (embedding vector_cosine_ops);


-- =====================================================================
-- 3. MEMORY CONNECTIONS
-- =====================================================================
create table if not exists memory_connections (
    id                  uuid primary key default gen_random_uuid(),
    company_id          uuid not null references companies(id) on delete cascade,
    memory_a            uuid not null references memories(id) on delete cascade,
    memory_b            uuid not null references memories(id) on delete cascade,
    connection_type     text not null default 'related',
    -- related / caused_by / led_to / contradicts / supersedes
    strength            float default 1.0,
    reason              text,
    created_at          timestamptz default now(),
    unique(memory_a, memory_b, connection_type)
);

create index if not exists idx_connections_company
    on memory_connections (company_id);

create index if not exists idx_connections_a
    on memory_connections (memory_a, strength desc);

create index if not exists idx_connections_b
    on memory_connections (memory_b, strength desc);


-- =====================================================================
-- 4. MEMORY CONTRADICTIONS
-- =====================================================================
create table if not exists memory_contradictions (
    id                  uuid primary key default gen_random_uuid(),
    company_id          uuid not null references companies(id) on delete cascade,
    memory_a            uuid not null references memories(id) on delete cascade,
    memory_b            uuid not null references memories(id) on delete cascade,
    reason              text not null,
    severity            text default 'medium',  -- low / medium / high
    resolved            boolean default false,
    resolution_strategy text,
    winner_memory       uuid references memories(id),
    -- FIX: uses users_profile instead of auth.users (Clerk project)
    resolved_by         uuid references users_profile(id),
    resolved_at         timestamptz,
    created_at          timestamptz default now()
);

create index if not exists idx_contradictions_company
    on memory_contradictions (company_id, resolved);

create index if not exists idx_contradictions_pending
    on memory_contradictions (company_id, created_at desc)
    where resolved = false;


-- =====================================================================
-- 5. USER PREFERENCES
-- =====================================================================
create table if not exists user_preferences (
    id                      uuid primary key default gen_random_uuid(),
    company_id              uuid not null references companies(id) on delete cascade,
    -- FIX: uses users_profile instead of auth.users (Clerk project)
    user_id                 uuid not null references users_profile(id) on delete cascade,
    tone                    text default 'professional',
    response_length         text default 'medium',
    format                  text default 'mixed',
    technical_level         text default 'medium',
    decision_style          text default 'mixed',
    preferred_language      text default 'en',
    likes                   text[],
    dislikes                text[],
    notification_style      text default 'immediate',
    memory_save_preference  text default 'auto_save',
    proactive_suggestions   boolean default true,
    briefing_preferences    jsonb default '{}',
    notes                   text,
    interaction_count       int default 0,
    created_at              timestamptz default now(),
    updated_at              timestamptz default now(),
    unique(company_id, user_id)
);

create index if not exists idx_preferences_user
    on user_preferences (company_id, user_id);


-- =====================================================================
-- 6. MEMORY INDEX
-- =====================================================================
create table if not exists memory_index (
    id                      uuid primary key default gen_random_uuid(),
    company_id              uuid not null references companies(id) on delete cascade,
    company_snapshot        text,
    dept_summaries          jsonb default '{}',
    key_facts               text[] default '{}',
    active_goals            text[] default '{}',
    hot_topics              text[] default '{}',
    recent_decisions        text[] default '{}',
    competitor_intel        text,
    pending_decisions       text[] default '{}',
    memory_gaps             text[] default '{}',
    last_search_topics      text[] default '{}',
    aggregated_preferences  jsonb default '{}',
    total_memories          int default 0,
    hot_count               int default 0,
    warm_count              int default 0,
    cold_count              int default 0,
    archive_count           int default 0,
    health_score            int default 100,
    last_compression        timestamptz,
    last_updated            timestamptz default now(),
    update_count            int default 0,
    unique(company_id)
);

create index if not exists idx_memory_index_company
    on memory_index (company_id);


-- =====================================================================
-- 7. DECISION OUTCOMES
-- =====================================================================
create table if not exists decision_outcomes (
    id                      uuid primary key default gen_random_uuid(),
    company_id              uuid not null references companies(id) on delete cascade,
    decision_id             uuid,
    decision_memory_id      uuid references memories(id) on delete set null,
    decision_text           text not null,
    decision_date           timestamptz default now(),
    outcome_status          text default 'pending',  -- pending / successful / partial / failed
    outcome_text            text,
    outcome_date            timestamptz,
    metrics_before          jsonb,
    metrics_after           jsonb,
    learnings               text[],
    would_repeat            boolean,
    attribution_confidence  float default 0.70,
    created_at              timestamptz default now(),
    updated_at              timestamptz default now()
);

create index if not exists idx_outcomes_company
    on decision_outcomes (company_id, outcome_status);

create index if not exists idx_outcomes_decision
    on decision_outcomes (decision_id)
    where decision_id is not null;


-- =====================================================================
-- 8. MEMORY ACCESS LOG
-- =====================================================================
create table if not exists memory_access_log (
    id                  uuid primary key default gen_random_uuid(),
    company_id          uuid not null references companies(id) on delete cascade,
    memory_id           uuid references memories(id) on delete set null,
    summary_id          uuid references memory_summaries(id) on delete set null,
    accessor_type       text,   -- ceo / agent / user / system
    accessor_id         text,
    access_type         text,   -- search / direct / surfaced / trigger
    query               text,
    session_id          text,
    relevance_score     float,
    accessed_at         timestamptz default now()
);

create index if not exists idx_access_log_company
    on memory_access_log (company_id, accessed_at desc);

create index if not exists idx_access_log_memory
    on memory_access_log (memory_id, accessed_at desc)
    where memory_id is not null;


-- =====================================================================
-- 9. MEMORY FEEDBACK
-- =====================================================================
create table if not exists memory_feedback (
    id                  uuid primary key default gen_random_uuid(),
    company_id          uuid not null references companies(id) on delete cascade,
    memory_id           uuid not null references memories(id) on delete cascade,
    -- FIX: uses users_profile instead of auth.users (Clerk project)
    user_id             uuid not null references users_profile(id) on delete cascade,
    feedback_type       text not null,  -- helpful / wrong / outdated / irrelevant / incomplete
    comment             text,
    correct_value       text,
    action_taken        text,
    old_confidence      float,
    new_confidence      float,
    created_at          timestamptz default now()
);

create index if not exists idx_feedback_company
    on memory_feedback (company_id, created_at desc);

create index if not exists idx_feedback_memory
    on memory_feedback (memory_id, feedback_type);

create index if not exists idx_feedback_wrong
    on memory_feedback (company_id, feedback_type)
    where feedback_type in ('wrong', 'outdated');


-- =====================================================================
-- 10. MEMORY SEARCH LOG
-- =====================================================================
create table if not exists memory_search_log (
    id                  uuid primary key default gen_random_uuid(),
    company_id          uuid not null references companies(id) on delete cascade,
    query_text          text not null,
    query_embedding     vector(1536),
    results_count       int default 0,
    top_result_id       uuid references memories(id) on delete set null,
    top_score           float,
    was_helpful         boolean,
    department_filter   text,
    agent_filter        text,
    category_filter     text,
    session_id          text,
    searched_by         text,
    searched_at         timestamptz default now()
);

create index if not exists idx_search_log_company
    on memory_search_log (company_id, searched_at desc);

create index if not exists idx_search_log_no_results
    on memory_search_log (company_id, results_count)
    where results_count = 0;


-- =====================================================================
-- 11. MEMORY TAGS
-- =====================================================================
create table if not exists memory_tags (
    id                  uuid primary key default gen_random_uuid(),
    company_id          uuid not null references companies(id) on delete cascade,
    memory_id           uuid not null references memories(id) on delete cascade,
    tag                 text not null,
    created_by          text default 'system',
    created_at          timestamptz default now(),
    unique(memory_id, tag)
);

create index if not exists idx_tags_company_tag
    on memory_tags (company_id, tag);

create index if not exists idx_tags_memory
    on memory_tags (memory_id);

create index if not exists idx_tags_popular
    on memory_tags (company_id, tag, created_at desc);


-- =====================================================================
-- LIFECYCLE FUNCTIONS
-- =====================================================================

create or replace function apply_relevance_decay()
returns void as $$
begin
    update memories
    set relevance_score = case
        when created_at > now() - interval '30 days'  then 1.0
        when created_at > now() - interval '90 days'  then 0.70
        when created_at > now() - interval '180 days' then 0.50
        when created_at > now() - interval '365 days' then 0.30
        else 0.15
    end
    where status = 'active'
      and permanent = false;
end;
$$ language plpgsql;


create or replace function compress_to_warm(p_company_id uuid)
returns int as $$
declare v_count int;
begin
    update memories
    set compression_level = 'warm'
    where company_id      = p_company_id
      and compression_level = 'hot'
      and status          = 'active'
      and permanent       = false
      and created_at      < now() - interval '30 days';

    get diagnostics v_count = row_count;

    insert into memory_lifecycle_log (company_id, action, memories_affected, compression_level)
    values (p_company_id, 'compressed_to_warm', v_count, 'warm');

    return v_count;
end;
$$ language plpgsql;


create or replace function compress_to_cold(p_company_id uuid)
returns int as $$
declare v_count int;
begin
    update memories
    set compression_level = 'cold'
    where company_id      = p_company_id
      and compression_level = 'warm'
      and status          = 'active'
      and permanent       = false
      and created_at      < now() - interval '90 days';

    get diagnostics v_count = row_count;

    insert into memory_lifecycle_log (company_id, action, memories_affected, compression_level)
    values (p_company_id, 'compressed_to_cold', v_count, 'cold');

    return v_count;
end;
$$ language plpgsql;


create or replace function archive_old_memories(p_company_id uuid)
returns int as $$
declare v_count int;
begin
    update memories
    set compression_level = 'archive',
        status            = 'archived'
    where company_id      = p_company_id
      and compression_level = 'cold'
      and status          = 'active'
      and permanent       = false
      and created_at      < now() - interval '365 days';

    get diagnostics v_count = row_count;

    insert into memory_lifecycle_log (company_id, action, memories_affected, compression_level)
    values (p_company_id, 'archived', v_count, 'archive');

    return v_count;
end;
$$ language plpgsql;


create or replace function smart_delete_memories(p_company_id uuid)
returns int as $$
declare v_count int;
begin
    update memories
    set status = 'deleted'
    where company_id      = p_company_id
      and status          = 'archived'
      and permanent       = false
      and times_referenced = 0
      and confidence_score < 0.5
      and importance_score < 0.3
      and created_at      < now() - interval '2 years'
      and id not in (
          select memory_a from memory_connections where company_id = p_company_id
          union
          select memory_b from memory_connections where company_id = p_company_id
      );

    get diagnostics v_count = row_count;

    insert into memory_lifecycle_log (company_id, action, memories_affected, compression_level)
    values (p_company_id, 'deleted', v_count, 'archive');

    return v_count;
end;
$$ language plpgsql;


create or replace function delete_expired_memories()
returns int as $$
declare v_count int;
begin
    update memories
    set status = 'deleted'
    where expires_at is not null
      and expires_at < now()
      and status     = 'active'
      and permanent  = false;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$ language plpgsql;


create or replace function calculate_memory_health(p_company_id uuid)
returns int as $$
declare
    v_score                 int := 100;
    v_recent_count          int;
    v_avg_confidence        float;
    v_contradiction_count   int;
    v_referenced_ratio      float;
    v_feedback_wrong_count  int;
begin
    select count(*) into v_recent_count
    from memories
    where company_id = p_company_id and status = 'active' and compression_level = 'hot';

    if v_recent_count < 10 then v_score := v_score - 20; end if;

    select avg(confidence_score) into v_avg_confidence
    from memories
    where company_id = p_company_id and status = 'active';

    if v_avg_confidence < 0.7 then v_score := v_score - 15; end if;

    select count(*) into v_contradiction_count
    from memory_contradictions
    where company_id = p_company_id and resolved = false;

    if v_contradiction_count > 3  then v_score := v_score - 10; end if;
    if v_contradiction_count > 10 then v_score := v_score - 10; end if;

    select
        (count(*) filter (where times_referenced > 0))::float
        / nullif(count(*), 0)::float
    into v_referenced_ratio
    from memories
    where company_id = p_company_id
      and status = 'active'
      and created_at < now() - interval '30 days';

    if v_referenced_ratio < 0.3 then v_score := v_score - 10; end if;

    select count(*) into v_feedback_wrong_count
    from memory_feedback
    where company_id  = p_company_id
      and feedback_type in ('wrong', 'outdated')
      and created_at  > now() - interval '30 days';

    if v_feedback_wrong_count > 5  then v_score := v_score - 10; end if;
    if v_feedback_wrong_count > 15 then v_score := v_score - 15; end if;

    return greatest(v_score, 0);
end;
$$ language plpgsql;


create or replace function run_memory_lifecycle(p_company_id uuid)
returns jsonb as $$
declare
    v_warm    int;
    v_cold    int;
    v_archive int;
    v_delete  int;
    v_expired int;
    v_health  int;
begin
    perform apply_relevance_decay();
    v_expired := delete_expired_memories();
    v_warm    := compress_to_warm(p_company_id);
    v_cold    := compress_to_cold(p_company_id);
    v_archive := archive_old_memories(p_company_id);
    v_delete  := smart_delete_memories(p_company_id);
    v_health  := calculate_memory_health(p_company_id);

    insert into memory_index (company_id) values (p_company_id)
    on conflict (company_id) do nothing;

    update memory_index
    set
        total_memories   = (select count(*) from memories where company_id = p_company_id and status = 'active'),
        hot_count        = (select count(*) from memories where company_id = p_company_id and status = 'active' and compression_level = 'hot'),
        warm_count       = (select count(*) from memories where company_id = p_company_id and status = 'active' and compression_level = 'warm'),
        cold_count       = (select count(*) from memories where company_id = p_company_id and status = 'active' and compression_level = 'cold'),
        archive_count    = (select count(*) from memories where company_id = p_company_id and status = 'archived'),
        health_score     = v_health,
        last_compression = now(),
        last_updated     = now()
    where company_id = p_company_id;

    return jsonb_build_object(
        'expired_deleted', v_expired,
        'warm_compressed', v_warm,
        'cold_compressed', v_cold,
        'archived',        v_archive,
        'deleted',         v_delete,
        'health_score',    v_health,
        'ran_at',          now()
    );
end;
$$ language plpgsql;


create or replace function search_memories(
    p_company_id        uuid,
    p_query_embedding   vector(1536),
    p_department_id     uuid    default null,
    p_agent_id          text    default null,
    p_memory_category   text    default null,
    p_privacy_level     text    default 'public',
    p_min_confidence    float   default 0.5,
    p_max_results       int     default 5
)
returns table (
    id                  uuid,
    content             text,
    memory_type         text,
    memory_category     text,
    confidence_score    float,
    importance_score    float,
    relevance_score     float,
    similarity          float,
    final_score         float,
    compression_level   text,
    created_at          timestamptz
) as $$
begin
    return query
    select
        m.id,
        m.content,
        m.memory_type,
        m.memory_category,
        m.confidence_score,
        m.importance_score,
        m.relevance_score,
        (1 - (m.embedding <=> p_query_embedding))::float        as similarity,
        (
            (1 - (m.embedding <=> p_query_embedding))
            * m.relevance_score
            * m.confidence_score
            * (1 + m.importance_score * 0.3)
        )::float                                                 as final_score,
        m.compression_level,
        m.created_at
    from memories m
    where m.company_id       = p_company_id
      and m.status           = 'active'
      and m.verified         = true
      and m.confidence_score >= p_min_confidence
      and (p_department_id   is null or m.department_id = p_department_id)
      and (p_agent_id        is null or m.agent_id      = p_agent_id)
      and (p_memory_category is null or m.memory_category = p_memory_category)
      and m.privacy_level    in ('public', p_privacy_level)
      and (1 - (m.embedding <=> p_query_embedding)) > 0.65
    order by final_score desc
    limit p_max_results;
end;
$$ language plpgsql;


-- =====================================================================
-- TRIGGERS
-- =====================================================================

create or replace function trigger_set_updated_at()
returns trigger as $$
begin
    new.updated_at = now();
    return new;
end;
$$ language plpgsql;

drop trigger if exists trg_preferences_updated_at on user_preferences;
create trigger trg_preferences_updated_at
    before update on user_preferences
    for each row execute function trigger_set_updated_at();

drop trigger if exists trg_outcomes_updated_at on decision_outcomes;
create trigger trg_outcomes_updated_at
    before update on decision_outcomes
    for each row execute function trigger_set_updated_at();


create or replace function fn_increment_memory_reference()
returns trigger as $$
begin
    if new.memory_id is not null then
        update memories
        set times_referenced   = times_referenced + 1,
            last_referenced_at = now()
        where id = new.memory_id;
    end if;
    return new;
end;
$$ language plpgsql;

drop trigger if exists trg_increment_reference on memory_access_log;
create trigger trg_increment_reference
    after insert on memory_access_log
    for each row execute function fn_increment_memory_reference();


create or replace function fn_apply_feedback_to_memory()
returns trigger as $$
begin
    if new.feedback_type in ('wrong', 'outdated') then
        update memories
        set confidence_score  = greatest(confidence_score - 0.20, 0.10),
            verified          = false,
            has_contradiction = true
        where id = new.memory_id;
    elsif new.feedback_type = 'helpful' then
        update memories
        set confidence_score = least(confidence_score + 0.05, 1.0)
        where id = new.memory_id;
    end if;
    return new;
end;
$$ language plpgsql;

drop trigger if exists trg_apply_feedback on memory_feedback;
create trigger trg_apply_feedback
    after insert on memory_feedback
    for each row execute function fn_apply_feedback_to_memory();


-- =====================================================================
-- ROW LEVEL SECURITY
-- =====================================================================
-- NOTE: Backend uses service_role key which bypasses RLS automatically.
-- This function is a placeholder — tighten when Clerk JWT is
-- configured as a Supabase JWT provider.

create or replace function is_company_member(p_company_id uuid)
returns boolean as $$
begin
    -- service_role always bypasses RLS, so this only affects
    -- anon/direct DB access (none in current setup).
    return true;
end;
$$ language plpgsql security definer;


-- Enable RLS on all new tables
alter table memory_summaries        enable row level security;
alter table memory_connections      enable row level security;
alter table memory_contradictions   enable row level security;
alter table user_preferences        enable row level security;
alter table memory_index            enable row level security;
alter table decision_outcomes       enable row level security;
alter table memory_access_log       enable row level security;
alter table memory_feedback         enable row level security;
alter table memory_search_log       enable row level security;
alter table memory_tags             enable row level security;

-- DROP before CREATE to make migration re-runnable
drop policy if exists summaries_isolation        on memory_summaries;
drop policy if exists connections_isolation      on memory_connections;
drop policy if exists contradictions_isolation   on memory_contradictions;
drop policy if exists preferences_isolation      on user_preferences;
drop policy if exists index_isolation            on memory_index;
drop policy if exists outcomes_isolation         on decision_outcomes;
drop policy if exists access_log_isolation       on memory_access_log;
drop policy if exists feedback_isolation         on memory_feedback;
drop policy if exists search_log_isolation       on memory_search_log;
drop policy if exists tags_isolation             on memory_tags;

create policy summaries_isolation       on memory_summaries        for all using (is_company_member(company_id));
create policy connections_isolation     on memory_connections       for all using (is_company_member(company_id));
create policy contradictions_isolation  on memory_contradictions    for all using (is_company_member(company_id));
create policy preferences_isolation     on user_preferences         for all using (is_company_member(company_id));
create policy index_isolation           on memory_index             for all using (is_company_member(company_id));
create policy outcomes_isolation        on decision_outcomes        for all using (is_company_member(company_id));
create policy access_log_isolation      on memory_access_log        for all using (is_company_member(company_id));
create policy feedback_isolation        on memory_feedback          for all using (is_company_member(company_id));
create policy search_log_isolation      on memory_search_log        for all using (is_company_member(company_id));
create policy tags_isolation            on memory_tags              for all using (is_company_member(company_id));

-- memories table — only add policy if not already done
-- (migration 006 may not have added RLS, so we add here safely)
alter table memories enable row level security;
drop policy if exists memories_isolation on memories;
create policy memories_isolation on memories for all using (is_company_member(company_id));


-- =====================================================================
-- DONE
-- Tables: 10 new + memories extended
-- Functions: 9
-- Triggers: 5
-- RLS: 11 policies
-- =====================================================================
