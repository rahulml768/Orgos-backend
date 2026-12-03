-- AI visibility tracking: the same buyer questions asked of the AI answer engines every week,
-- so "named in 6% of answers" can become "9% this week" - a trend, not a one-off scan.

create table if not exists ai_visibility_tracking (
    company_id   uuid primary key references companies(id) on delete cascade,
    questions    jsonb not null default '[]'::jsonb,       -- fixed set: a changed set restarts the trend
    competitors  jsonb not null default '[]'::jsonb,
    enabled      boolean not null default true,
    created_at   timestamptz not null default now(),
    updated_at   timestamptz not null default now()
);
create index if not exists ai_visibility_tracking_enabled on ai_visibility_tracking(enabled) where enabled;

create table if not exists ai_visibility_scans (
    id               uuid primary key default gen_random_uuid(),
    company_id       uuid not null references companies(id) on delete cascade,
    week_start       date not null,                          -- the Monday (UTC) this scan stands for
    status           text not null default 'running'
                     check (status in ('running', 'done', 'failed')),
    attempts         int not null default 1,                 -- also the version a takeover must match
    worker           text,
    score            numeric(5, 1),                          -- % of answers that name us or cite our site
    engines          jsonb not null default '{}'::jsonb,
    share_of_voice   jsonb not null default '{}'::jsonb,
    gaps             jsonb not null default '[]'::jsonb,
    answers          jsonb not null default '[]'::jsonb,
    top_cited_sites  jsonb not null default '[]'::jsonb,
    questions        jsonb not null default '[]'::jsonb,
    error            text,
    started_at       timestamptz not null default now(),
    finished_at      timestamptz,
    -- One scan per company per week, whichever worker inserts first: no week is paid for twice.
    unique (company_id, week_start)
);
create index if not exists ai_visibility_scans_history on ai_visibility_scans(company_id, week_start desc);

alter table ai_visibility_tracking enable row level security;
alter table ai_visibility_scans enable row level security;
notify pgrst, 'reload schema';
