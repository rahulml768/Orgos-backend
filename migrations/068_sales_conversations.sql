-- Step 2: the thread. What we said, what they said, and which campaign it came from.
--
-- Stages tell you where a lead is. They cannot tell an agent what to write back, because a
-- timestamp is not a conversation. These three tables exist so that when someone replies,
-- the agent answering them can read what was actually said - and so "what did we send this
-- person" has an answer that is not somebody's memory.

-- ── Campaigns ───────────────────────────────────────────────────────────────
-- A mirror, not the source of truth. Smartlead, Instantly, Lemlist and Apollo own the
-- sending; this row exists so a message can say which campaign produced it, and so a
-- provider's id can be found again after a failure. `provider` is a name, not a coupling:
-- every one of them has campaigns, and swapping platforms should cost a column value.
create table if not exists sales_campaigns (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,

    name text not null,
    provider text,                     -- smartlead | instantly | lemlist | apollo | manual
    provider_campaign_id text,
    status text not null default 'draft',   -- draft | active | paused | finished
    goal text,

    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

create index if not exists idx_campaigns_company on sales_campaigns(company_id, status);
create unique index if not exists idx_campaigns_provider_ref
    on sales_campaigns(company_id, provider, provider_campaign_id)
    where provider_campaign_id is not null;

-- ── Conversations ───────────────────────────────────────────────────────────
-- One per lead. A lead worked twice - Q1 outbound, Q3 re-engagement - is still one thread
-- to the person on the other end, and campaign_id lives on the message so "which campaign
-- produced this reply" stays answerable without splitting the thread they experienced.
--
-- Its status answers a different question from the lead's: the lead's says where in the
-- pipeline, this one says what the thread needs NOW. They are kept apart on purpose, and
-- the rule that stops them drifting is that a conversation never sets a pipeline stage
-- directly - a worker does, after reading it.
create table if not exists conversations (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    lead_id uuid not null references leads(id) on delete cascade,

    status text not null default 'awaiting_reply',  -- awaiting_reply | needs_human | closed
    needs_human_reason text,           -- why it stopped: price, legal, anger, opt-out
    assigned_agent text,               -- role that last handled it

    last_message_at timestamptz,
    last_reply_at timestamptz,

    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

create unique index if not exists idx_conversations_lead on conversations(lead_id);
create index if not exists idx_conversations_company_status
    on conversations(company_id, status, last_reply_at desc);

-- ── Messages ────────────────────────────────────────────────────────────────
-- Every message in both directions. This is what a reply agent reads before it writes, and
-- the only honest answer to "what did we actually send them".
create table if not exists messages (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    lead_id uuid not null references leads(id) on delete cascade,
    conversation_id uuid references conversations(id) on delete cascade,
    campaign_id uuid references sales_campaigns(id) on delete set null,

    direction text not null,           -- outbound | inbound
    channel text not null default 'email',   -- email | linkedin
    provider text,
    provider_message_id text,

    subject text,
    body text,
    sent_at timestamptz,
    received_at timestamptz,

    created_at timestamptz default now()
);

create index if not exists idx_messages_conversation
    on messages(conversation_id, created_at);
create index if not exists idx_messages_lead on messages(lead_id, created_at);
-- The same message must not land twice. A provider redelivers, a retry runs, an import is
-- re-run: without this the thread an agent reads gains a duplicate and it answers the same
-- sentence twice.
create unique index if not exists idx_messages_provider_ref
    on messages(company_id, provider, provider_message_id)
    where provider_message_id is not null;

notify pgrst, 'reload schema';
