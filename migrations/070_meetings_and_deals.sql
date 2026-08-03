-- Step 5: the last two stages get somewhere to live.
--
-- The flow ends "Meeting → Proposal → Deal Won" and neither had a row. A close plan was a
-- document, a won deal was a status word, and nothing could say what a deal was worth or
-- when it was expected - so a forecast had to be pasted in by hand from somebody's memory.

-- ── Meetings ────────────────────────────────────────────────────────────────
-- Deliberately thin. A calendar integration owns scheduling; this records that a meeting
-- exists, which is what moves a lead and what a pipeline needs to count. When a calendar is
-- connected, provider_event_ref is how the two are matched rather than duplicated.
create table if not exists meetings (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    lead_id uuid not null references leads(id) on delete cascade,
    conversation_id uuid references conversations(id) on delete set null,

    scheduled_for timestamptz,
    status text not null default 'booked',   -- booked | held | no_show | cancelled
    provider text,                     -- google_calendar | calendly | manual
    provider_event_ref text,
    notes text,

    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

create index if not exists idx_meetings_company_when
    on meetings(company_id, scheduled_for desc);
create index if not exists idx_meetings_lead on meetings(lead_id, scheduled_for desc);
create unique index if not exists idx_meetings_provider_ref
    on meetings(company_id, provider, provider_event_ref)
    where provider_event_ref is not null;

-- ── Deals ───────────────────────────────────────────────────────────────────
-- A lead is a company we might sell to; a deal is a specific opportunity with a value and a
-- close date, and one company can produce several over years. That is why this is a second
-- table and not four more columns on leads.
--
-- The CRM fields are here from the start for the same reason they are on leads: when one is
-- connected it becomes the system of record, and a deal that cannot be matched to its row
-- over there is a number that will quietly disagree with the CRM's forever.
create table if not exists deals (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    lead_id uuid not null references leads(id) on delete cascade,

    name text not null,
    value numeric,                     -- null until somebody states one - never guessed
    currency text default 'USD',
    stage text not null default 'proposal',  -- proposal | negotiation | won | lost
    expected_close date,
    lost_reason text,

    proposal_report_id text,           -- the proposal document this deal was opened from
    notes text,

    crm_provider text,
    crm_ref text,
    crm_synced_at timestamptz,

    created_at timestamptz default now(),
    updated_at timestamptz default now(),
    closed_at timestamptz
);

create index if not exists idx_deals_company_stage on deals(company_id, stage);
create index if not exists idx_deals_lead on deals(lead_id, created_at desc);

comment on column deals.value is
    'Null until somebody states a figure. A deal worth "probably about 20k" is a deal worth
     nothing yet - a guessed value is the one number that makes a forecast confidently
     wrong, and this whole system exists to stop invented figures reading as facts.';

notify pgrst, 'reload schema';

