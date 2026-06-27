-- =====================================
-- COMMITMENTS (Alex's working memory)
-- Tracks promises / follow-ups Alex makes so they survive across sessions.
-- Distinct from `memories` (long-term semantic knowledge) — commitments have
-- an open→done lifecycle so Alex can proactively surface what's still pending.
-- =====================================

create table commitments (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    thread_id text,                         -- chat session it originated from
    description text not null,              -- what was promised / to follow up
    owner text default 'alex',              -- 'alex' | user | employee name
    due_date date,                          -- optional deadline
    status text not null default 'open',    -- open | done | cancelled
    source text,                            -- message/context that triggered it
    created_at timestamptz default now(),
    resolved_at timestamptz
);

create index idx_commitments_company_id on commitments(company_id);
create index idx_commitments_company_status on commitments(company_id, status);
