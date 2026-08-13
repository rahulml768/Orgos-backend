-- =====================================
-- EMAIL AS A WAY IN.
--
-- Alex has thirty-nine tools and no way to see what a customer actually said. Everything
-- she knows arrives because the founder typed it. This is the first inbound channel that
-- is not a chat window: the founder forwards a customer's email to an address we own, and
-- it lands here.
--
-- DELIBERATELY NOT THE WHOLE INBOX. Connecting Gmail means asking for read access to
-- every message a founder has ever received, and a Google review to justify it. Forwarding
-- asks for nothing: the founder decides, one email at a time, what Alex is allowed to see.
-- The inbox comes later, on the same spine, once this one flow is proven.
--
-- TWO TABLES' WORTH OF WORK, ONE COLUMN AND ONE TABLE:
--
--   companies.inbound_token   which company a forwarded email belongs to
--   inbound_emails            what arrived, stored before anything tries to understand it
--
-- WHY A TOKEN AND NOT THE COMPANY NAME. The address is a plus-suffix on an address we
-- own - alex+<token>@... - and it travels in public: in the founder's sent folder, in
-- their mail client's autocomplete, in any thread they forward on. A guessable suffix
-- ("+nucleo") lets a stranger address a specific workspace. The token is random, so
-- knowing one company's address tells you nothing about anyone else's. It is not a
-- secret - it cannot be, it is an email address - which is why it never authorises
-- anything on its own: the SENDER still has to be a member. The token says WHICH
-- workspace; membership says WHETHER.
--
-- WHY RAW IS STORED. A forwarded email carries the original headers inside its body, and
-- Gmail, Outlook and Apple Mail each write that block differently - mobile clients
-- differently again. Parsing it will fail, repeatedly, and every failure is a founder
-- being asked to forward the same email a second time. Keeping the raw payload means a
-- parser can be fixed and re-run over everything that already arrived.
-- =====================================

-- The default is what gives every company created AFTER this migration an address without
-- onboarding having to remember. Built from gen_random_uuid(), which is core Postgres -
-- gen_random_bytes() would have read better but lives in pgcrypto, and a migration that
-- depends on an extension being enabled is a migration that fails on the one database
-- where it is not.
alter table companies
  add column if not exists inbound_token text
  default substr(replace(gen_random_uuid()::text, '-', ''), 1, 16);

-- And the belt for rows that predate the default. A company with no token has no address,
-- and mail to an address that resolves to nothing vanishes with no error anywhere.
update companies
   set inbound_token = substr(replace(gen_random_uuid()::text, '-', ''), 1, 16)
 where inbound_token is null;

create unique index if not exists companies_inbound_token_unique
  on companies (inbound_token) where inbound_token is not null;

comment on column companies.inbound_token is
  'Random suffix identifying this workspace in an inbound address (alex+<token>@...). '
  'Public by nature - it travels in every forwarded thread - so it never authorises '
  'anything by itself; the sender must still be a company member. Rotate it by setting '
  'a new value: the old address then resolves to nothing and is dropped.';

create table if not exists inbound_emails (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,

    -- Who forwarded it. Not the customer - the member of this company whose mail client
    -- sent it to us, and the only reason we accepted it at all.
    forwarded_by      text not null,
    forwarded_by_user uuid,

    -- The provider's id for this delivery. Inbound providers retry, and a retry that runs
    -- the work twice is two drafts of the same reply. Unique, so the second delivery
    -- collides instead of duplicating.
    message_id text not null,

    subject   text,
    to_address text,          -- the alex+<token>@ address it was sent to, as received

    -- Everything the provider sent, untouched. Parsing happens later and will be wrong
    -- at first; this is what makes fixing it possible without asking anyone to forward
    -- the email again.
    raw jsonb not null,

    -- Filled by the step that reads the forwarded headers. Null until then, and null is
    -- an honest answer: it means we have not looked yet, or we looked and could not tell.
    original_from text,
    original_to   text,

    -- Set by triage, later. 'received' is where everything starts.
    status text not null default 'received',

    received_at timestamptz not null default now()
);

-- One row per delivery. This is the dedupe, and it is a constraint rather than a check in
-- code because two retries can arrive at once and both find nothing when they look.
create unique index if not exists inbound_emails_message_unique
  on inbound_emails (company_id, message_id);

create index if not exists inbound_emails_company_received
  on inbound_emails (company_id, received_at desc);

comment on table inbound_emails is
  'Customer emails a founder forwarded to Alex. Stored on arrival, before any parsing or '
  'judgement, so a failed parse costs a re-read and not a re-forward.';

notify pgrst, 'reload schema';
