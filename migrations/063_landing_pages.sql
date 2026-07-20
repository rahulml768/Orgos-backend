-- =====================================
-- LANDING PAGES — where a lead magnet actually lives.
--
-- The demand gen specialist could write a full landing page and it ended as a
-- document, the same dead end the blog had. A blog post gets read; a landing page is
-- the thing people actually convert on, so this was the more expensive gap of the two.
--
-- Content is structured JSON rather than Markdown because a landing page is not prose:
-- it is a headline, sections, objections, trust elements and one CTA, and the renderer
-- needs those parts separately to lay them out.
-- =====================================

create table if not exists landing_pages (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,

    slug text not null,
    title text not null,               -- internal name + <title>
    offer text,                        -- what is being given away / sold
    content jsonb not null default '{}',  -- headline, subhead, sections[], objections[], cta, trust[]

    -- What the form on this page collects, and what a submission is tagged as.
    form_fields jsonb default '[]',
    goal text,                         -- demo | trial | download | waitlist

    meta_description text,
    og_image_path text,

    status text not null default 'draft',  -- draft | published | archived
    author text,
    published_at timestamptz,

    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

create unique index if not exists idx_lp_company_slug on landing_pages(company_id, lower(slug));
create index if not exists idx_lp_company_status on landing_pages(company_id, status, published_at desc);

notify pgrst, 'reload schema';
