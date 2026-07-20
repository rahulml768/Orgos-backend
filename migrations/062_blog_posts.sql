-- =====================================
-- BLOG POSTS — where written content finally becomes a live page.
--
-- Content agents could write and a human could approve, but there was nowhere for
-- the result to go: the post ended as a document and the loop stopped. Three loops
-- were stuck on this one gap — SEO (nothing to index), leads (no page to convert on),
-- and the product story itself (nothing to point at and say "that's live").
--
-- Body is Markdown because that is what the content agents already produce; storing
-- HTML would mean converting on the way in and trusting agent-authored markup on the
-- way out.
-- =====================================

create table if not exists blog_posts (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,

    slug text not null,
    title text not null,
    excerpt text,                      -- shown in the list; also the meta description fallback
    body_markdown text not null,

    -- SEO
    meta_description text,
    og_image_path text,                -- a generated asset, when one exists
    keywords text[],                   -- what this post is targeting, from the SEO specialist

    status text not null default 'draft',  -- draft | published | archived
    author text,                       -- the agent (or person) who wrote it
    published_at timestamptz,

    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

-- A slug is a URL, so it must be unique per company — two posts at one address is a bug
-- that only shows up after both are live.
create unique index if not exists idx_blog_company_slug on blog_posts(company_id, lower(slug));
create index if not exists idx_blog_company_status on blog_posts(company_id, status, published_at desc);

notify pgrst, 'reload schema';
