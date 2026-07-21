-- =====================================
-- SIGNAL WATCH — the difference between answering when asked and speaking up on time.
--
-- Agents could already research anything on demand, but only on demand: an account
-- raised a round on Tuesday and nobody knew until someone happened to ask on Friday.
-- A watch is a standing instruction to keep looking at one outside thing.
--
-- Deliberately ONE shared table rather than a watchlist per department. The same
-- company is often watched by two teams for completely different reasons — Sales
-- wants the funding round, Marketing wants the repositioning — and fetching the
-- same entity twice would cost twice and drift apart. What differs per department
-- is not the looking, it is `watch_for` (why we care) and who reads the result,
-- so that is what department_id and watch_for carry.
-- =====================================

create table if not exists watched_entities (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,

    -- Which team's question this watch answers. Null = the company as a whole
    -- (Alex's own watches), which is why this is nullable rather than required.
    department_id uuid references departments(id) on delete cascade,

    entity_name text not null,          -- the account, competitor, person or market
    entity_type text default 'company', -- company | person | market | topic

    -- Why this is being watched, in the watcher's own words. Free text on purpose:
    -- a fixed enum of signal types would decide in advance what is worth noticing,
    -- and the interesting signal is usually the one nobody enumerated.
    watch_for text,

    added_by text,                      -- agent name, so a stale watch has an owner
    active boolean not null default true,
    last_checked_at timestamptz,

    created_at timestamptz default now(),

    -- One watch per entity per department. A second team watching the same company
    -- gets its own row with its own watch_for — that is the point.
    unique (company_id, department_id, entity_name)
);

create index if not exists idx_watched_company on watched_entities (company_id, active);
create index if not exists idx_watched_dept on watched_entities (company_id, department_id, active);
create index if not exists idx_watched_stale on watched_entities (active, last_checked_at);


create table if not exists entity_signals (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    watched_entity_id uuid not null references watched_entities(id) on delete cascade,

    headline text not null,
    detail text,
    signal_type text,                   -- whatever the sweep judged it to be
    source_url text,

    -- When we noticed, not when it happened — we usually cannot know the latter,
    -- and a guessed date would be a fabricated fact.
    observed_at timestamptz default now(),

    -- Cleared once a signal has been surfaced to a human, so the daily pass shows
    -- what is new instead of repeating the same three items every morning.
    surfaced_at timestamptz,

    created_at timestamptz default now(),

    -- The same headline arriving twice from two sweeps is the same event.
    unique (watched_entity_id, headline)
);

create index if not exists idx_signals_company on entity_signals (company_id, observed_at desc);
create index if not exists idx_signals_unsurfaced on entity_signals (company_id, surfaced_at);
create index if not exists idx_signals_entity on entity_signals (watched_entity_id, observed_at desc);
