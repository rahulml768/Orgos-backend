-- What we said to a candidate, and what they said back.
--
-- Sales already has this shape for leads, and it is deliberately NOT reused: those tables
-- hang off lead_id, and widening a working pipeline's schema to carry a second kind of
-- subject risks the thing that is already earning its keep. A candidate has exactly one
-- thread with a company, which is a simpler object than a lead's, so it gets its own.
--
-- The gap this closes is not politeness. Every message we send a candidate goes out from
-- the PLATFORM's mailbox, so when they hit reply it arrives with us and not with the
-- hiring company - into a mailbox nobody reads. The people most likely to reply are the
-- ones who care most, and they were the ones being dropped.

create table if not exists candidate_messages (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    candidate_id uuid not null references candidates(id) on delete cascade,

    direction text not null check (direction in ('outbound', 'inbound')),
    channel text not null default 'email',

    -- Why the message existed. Everything automatic carries the name of the event that
    -- caused it, so a thread can be read as a history of decisions rather than a pile of
    -- text - and so a duplicate send is visible as two rows with the same kind.
    kind text not null default 'reply',
        -- application_received | advanced | rejected | offer | interview | reply | manual

    subject text,
    body text,

    -- The address it actually went to or came from. Stored per message because a
    -- candidate's address on file can be corrected later, and the thread should still
    -- show where each message really went.
    address text,

    provider text,
    provider_message_id text,

    sent_at timestamptz,
    received_at timestamptz,
    created_at timestamptz default now()
);

create index if not exists idx_candidate_messages_thread
    on candidate_messages(candidate_id, created_at);
create index if not exists idx_candidate_messages_company
    on candidate_messages(company_id, created_at desc);

-- The same message must not land twice. A mail server redelivers, a poller re-reads a
-- folder, an import is run again: without this the thread a person reads gains a
-- duplicate, and a reply agent answers the same sentence twice.
create unique index if not exists idx_candidate_messages_provider_ref
    on candidate_messages(company_id, provider, provider_message_id)
    where provider_message_id is not null;

-- Who is waiting on US. Set when something arrives from the candidate, cleared when we
-- answer. A timestamp rather than a boolean because the useful question is not "is anyone
-- waiting" but "who has been waiting longest", which is the one a person can act on.
alter table candidates add column if not exists awaiting_reply_since timestamptz;

create index if not exists idx_candidates_awaiting_reply
    on candidates(company_id, awaiting_reply_since)
    where awaiting_reply_since is not null;

comment on column candidates.awaiting_reply_since is
    'When this candidate last wrote to us with no answer since. NULL means nobody is
     waiting on us. Derived state kept as a column on purpose: the question is asked
     across every candidate at once, by a scheduled pass, and answering it from the
     messages each time is a query per candidate on a link where each one costs a
     noticeable fraction of a second.';

notify pgrst, 'reload schema';
