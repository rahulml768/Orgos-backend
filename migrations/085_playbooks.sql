-- =====================================
-- PLAYBOOKS - approved wording Alex reuses, and the record of what earned that trust.
--
-- Every outbound message today is written fresh by an LLM and confirmed by hand. That is
-- correct for anything consequential and absurd for the fifth identical meeting
-- confirmation this week - the founder is re-reading a sentence they have already approved
-- four times, and the only thing that changed was a name and a time.
--
-- The unit of trust here is the PLAYBOOK, not the kind of email, and that distinction is
-- the whole safety argument:
--
--   "auto-send meeting confirmations"  - unbounded. An LLM writes new prose each time and
--                                        could say anything, under a category the founder
--                                        once approved.
--   "auto-send THIS playbook"          - bounded. The founder approved exact wording; only
--                                        the variables move. You know what will go out.
--
-- So `auto_send` lives on a playbook and can live nowhere else.
--
-- `approved_sends` is the evidence. Trust is not asked for by a classifier deciding what
-- looks routine - a classifier is wrong sometimes, and the cost is asymmetric: a false
-- "routine" sends an investor an email nobody read. It is earned from what the founder
-- has actually, repeatedly approved.
-- =====================================

create table if not exists playbooks (
    id           uuid primary key default gen_random_uuid(),
    company_id   uuid not null references companies(id) on delete cascade,

    name         text not null,
    provider     text not null,          -- gmail, slack, …
    action_name  text not null,          -- the vendor action this fills in for

    -- The approved wording, with {{variables}} left as holes.
    template     jsonb not null,         -- {"subject": "...", "body": "..."}
    variables    text[] not null default '{}',

    -- The only place automatic sending can be switched on.
    auto_send    boolean not null default false,

    times_used   integer not null default 0,
    created_at   timestamptz not null default now(),
    last_used_at timestamptz
);

create index if not exists idx_playbooks_company
    on playbooks(company_id, provider, action_name);

-- One name per company: a playbook is chosen BY name in conversation, so two called
-- "Meeting confirmation" is a coin flip over which wording goes out.
create unique index if not exists uq_playbooks_name
    on playbooks(company_id, lower(name));


-- =====================================
-- What the founder has actually approved. The evidence behind any offer to automate.
--
-- `skeleton` is the message with the parts that always change - dates, times, addresses,
-- numbers, links - replaced by markers. Two meeting confirmations to different people on
-- different days collapse to the same skeleton, which is what makes "you have approved
-- this five times" a statement about the WORDING rather than about the subject line.
-- =====================================

create table if not exists approved_sends (
    id           uuid primary key default gen_random_uuid(),
    company_id   uuid not null references companies(id) on delete cascade,

    provider     text not null,
    action_name  text not null,
    skeleton     text not null,
    props        jsonb,                  -- what actually went, for building a playbook from

    -- Set when this send came FROM a playbook, so a playbook's own use doesn't count as
    -- fresh evidence for automating it.
    playbook_id  uuid references playbooks(id) on delete set null,

    approved_at  timestamptz not null default now()
);

create index if not exists idx_approved_sends_lookup
    on approved_sends(company_id, provider, action_name, approved_at desc);

notify pgrst, 'reload schema';
