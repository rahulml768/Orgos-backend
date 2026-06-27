-- =====================================
-- NEWS FEED — reliable, pre-gathered daily news per company.
-- A scheduled job pulls articles from the company's trusted RSS feeds, scores
-- relevance against its profile, and stores them here. Agents read curated,
-- dated, trusted news from this table instead of doing live web searches —
-- consistent, fresh, and hallucination-free.
-- =====================================

create table if not exists news_feed (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,

    source_name text,                 -- e.g. "HubSpot Blog"
    source_url  text,                 -- the feed/domain
    source_type text default 'rss',   -- rss | web_search | manual

    title text not null,
    summary text,
    url text,
    published_at timestamptz,

    relevance_score int default 0,    -- 0-100 vs company profile
    industry_tags text[] default '{}',

    used_by_agents boolean default false,
    fetched_at timestamptz default now(),

    unique (company_id, url)          -- dedupe same article
);

create index if not exists idx_news_company_fresh
    on news_feed (company_id, published_at desc, relevance_score desc);
