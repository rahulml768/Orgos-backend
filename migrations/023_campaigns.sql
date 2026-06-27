-- =====================================
-- CAMPAIGNS — live paid campaigns the Campaign Manager owns, with safety
-- guardrails. A background Guardian checks active campaigns against these
-- guardrails and AUTO-PAUSES any that bleed cash (protective action — no
-- approval needed to stop spend; the human is alerted). Spend-increasing
-- actions (launch/scale) still require approval.
-- =====================================

create table if not exists campaigns (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    department_id uuid references departments(id) on delete set null,

    name text not null,
    platform text,                       -- meta_ads | google_ads | ...
    objective text,
    budget numeric,
    status text not null default 'active',  -- active | paused | ended

    guardrails jsonb default '{}',       -- {max_daily_spend, max_cpa, min_roas, max_spend_no_conv}
    last_metrics jsonb default '{}',     -- last observed {spend_today, conversions, cpa, roas}

    paused_at timestamptz,
    pause_reason text,
    external_ref text,                   -- ad-platform campaign id (for pause via Pipedream)
    created_by text,
    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

create index if not exists idx_campaigns_company_status on campaigns(company_id, status);
