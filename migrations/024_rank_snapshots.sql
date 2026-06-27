-- =====================================
-- RANK SNAPSHOTS — keyword position tracking over time for the SEO Specialist.
-- Each row is one keyword's position at a point in time. Trend (up/down) is
-- computed by comparing the latest snapshot to the previous one per keyword.
-- Positions come from a SERP API when a key is configured; otherwise best-effort.
-- =====================================

create table if not exists rank_snapshots (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    department_id uuid references departments(id) on delete set null,

    keyword text not null,
    url text,                              -- the ranking URL (if found)
    position int,                          -- 1-100, null = not in top results
    search_engine text default 'google',
    location text,                         -- geo context, e.g. 'United States'
    source text,                           -- 'serp_api' | 'best_effort' | 'manual'

    captured_at timestamptz default now()
);

create index if not exists idx_rank_company_keyword on rank_snapshots(company_id, keyword, captured_at desc);
