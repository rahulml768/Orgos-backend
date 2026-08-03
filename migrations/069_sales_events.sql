-- Step 3: the webhook does not call an agent.
--
-- A provider webhook that invokes an agent directly breaks three ways, all of them in
-- production and none of them visible:
--
--   * the agent errors and the event is GONE - the provider already saw a 200
--   * the provider delivers the same event TWICE, which it is entitled to do and will,
--     and the prospect gets two replies
--   * nothing can be replayed, so a bug found on Tuesday cannot be re-run against
--     Monday's traffic
--
-- So the endpoint writes a row here and returns. A worker processes it afterwards, and can
-- be re-run, rate-limited, or stopped without the provider ever noticing.

create table if not exists sales_events (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,

    provider text not null,            -- smartlead | instantly | lemlist | apollo | manual
    provider_event_id text,            -- their id for this delivery
    type text not null,                -- reply_received | bounced | unsubscribed | opened | sent

    lead_id uuid references leads(id) on delete set null,
    payload jsonb not null default '{}',   -- exactly what arrived, unedited

    status text not null default 'pending',  -- pending | processed | failed | ignored
    attempts int not null default 0,
    last_error text,
    processed_at timestamptz,

    created_at timestamptz default now()
);

-- The single most important line in the sales schema.
--
-- Everything else here can be fixed later. Without this, a redelivered webhook is processed
-- twice and a real person receives two replies - and no amount of later work un-sends the
-- second one.
create unique index if not exists idx_sales_events_provider_ref
    on sales_events(company_id, provider, provider_event_id)
    where provider_event_id is not null;

-- The worker's queue: oldest pending first, so nothing starves behind a busy hour.
create index if not exists idx_sales_events_pending
    on sales_events(company_id, status, created_at)
    where status = 'pending';

create index if not exists idx_sales_events_lead on sales_events(lead_id, created_at desc);

comment on column sales_events.payload is
    'The delivery exactly as it arrived. Kept whole and unedited so an event can be replayed
     against fixed code - a normalised copy is a copy of what we understood at the time,
     which is the thing most likely to have been wrong.';

comment on column sales_events.attempts is
    'Incremented before the work, not after. A worker that dies mid-event must not leave a
     row that looks untouched, or it retries forever and nobody sees why.';

notify pgrst, 'reload schema';
 