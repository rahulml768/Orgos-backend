-- =====================================
-- SEARCH CONFIG — per-company profile that makes agent web search contextual.
-- Agents enrich queries + score result relevance against THIS profile so they
-- never act on generic/off-topic/stale internet noise. All values are data —
-- nothing about a company is hardcoded in code.
-- =====================================

create table if not exists search_config (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade unique,
    target_audience     text[] default '{}',   -- e.g. {CTOs, "tech companies"}
    target_markets      text[] default '{}',   -- e.g. {Germany, India}
    competitors         text[] default '{}',   -- e.g. {HubSpot, Salesforce}
    goals               text[] default '{}',   -- e.g. {"lead generation", SEO}
    must_include_topics text[] default '{}',   -- always bias toward these
    must_exclude_topics text[] default '{}',   -- always drop results about these
    max_age_days        int    default 30,     -- freshness window
    created_at timestamptz default now(),
    updated_at timestamptz default now()
);
