-- =====================================
-- OKRs — Objectives & Key Results
-- Strategic layer above tasks. Alex creates/updates these dynamically from
-- conversation (no hardcoded goals). Key results carry target/current values so
-- progress is computed, and active OKRs are injected into Alex's context.
-- =====================================

create table if not exists objectives (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    title text not null,                       -- qualitative objective
    timeframe text,                            -- e.g. "Q3 2026", "H2 2026"
    status text not null default 'active',     -- active | achieved | missed | archived
    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

create table if not exists key_results (
    id uuid primary key default gen_random_uuid(),
    objective_id uuid not null references objectives(id) on delete cascade,
    company_id uuid not null references companies(id) on delete cascade,
    description text not null,                  -- measurable result
    target_value numeric,                       -- goal number
    current_value numeric default 0,            -- progress so far
    unit text,                                  -- $, %, users, etc.
    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

create index if not exists idx_objectives_company on objectives(company_id, status);
create index if not exists idx_key_results_objective on key_results(objective_id);
create index if not exists idx_key_results_company on key_results(company_id);
