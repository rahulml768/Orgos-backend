-- =====================================
-- LEADS — where an inbound lead actually lands.
--
-- Marketing could bring traffic and Sales could chase prospects, but there was no
-- table between them: a lead list lived in a chat reply and was gone by morning.
-- This is the handoff point — marketing captures, sales works it.
--
-- `source` is how they arrived (form, chat, import, agent), `source_detail` is the
-- specific page/campaign, and `utm` keeps whatever the link carried so attribution
-- is possible later without guessing.
-- =====================================

create table if not exists leads (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,

    email text,
    name text,
    phone text,
    company_name text,
    message text,                      -- what they typed in the form

    source text default 'form',        -- form | chat | import | agent | manual
    source_detail text,                -- landing page, campaign, lead magnet
    utm jsonb default '{}',            -- utm_source/medium/campaign as captured

    status text not null default 'new',-- new | qualified | contacted | converted | disqualified
    score int,                         -- set by qualification, null until judged
    qualification jsonb default '{}',  -- why it was scored that way
    assigned_to uuid,                  -- a real person, once someone owns it

    notes text,

    -- The CRM is the system of record for SALES once one is connected; this row stays
    -- as the capture point and keeps what a CRM has no idea about — which campaign,
    -- keyword or post produced this person, and what our agents concluded about them.
    -- Nothing is stored twice for its own sake: these three fields exist so a push can
    -- be confirmed, found again, and retried after a failure instead of silently lost.
    crm_provider text,                 -- hubspot | zoho_crm | pipedrive | salesforce
    crm_ref text,                      -- the id it got over there
    crm_synced_at timestamptz,
    crm_error text,                    -- why the last push failed, if it did

    captured_at timestamptz default now(),
    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

create index if not exists idx_leads_company_status on leads(company_id, status);
create index if not exists idx_leads_company_captured on leads(company_id, captured_at desc);
-- One person, one row per company: a repeat form fill should update, not duplicate.
create unique index if not exists idx_leads_company_email
    on leads(company_id, lower(email)) where email is not null;

notify pgrst, 'reload schema';
