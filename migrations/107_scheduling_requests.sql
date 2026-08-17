-- =====================================
-- A CONVERSATION ABOUT WHEN, HELD OPEN.
--
-- Every other outbound thing this product does is one-shot: a reply is drafted, approved,
-- sent, and the row is finished. Scheduling is not one-shot. It is "here are three times",
-- then four days of silence, then a sentence - "tuesday works" - that means nothing at all
-- unless something still remembers what was offered.
--
-- Without a row here that sentence arrives as an ordinary email and is triaged as one. The
-- times were in a message nobody kept, so there is nothing for "tuesday" to resolve
-- against, and the founder gets handed a reply to a question the product asked and forgot.
--
-- WHAT MAKES THIS SAFE IS `options`. A reply can only ever book a time that is IN this
-- column. Anything else - a day they counter-proposed, a vaguer "next week sometime" - is
-- not booked here; it comes back as a fresh offer or it goes to the founder. Which bounds
-- the worst case of a misread reply to the wrong row from a list the founder already saw,
-- rather than a meeting invented out of somebody's prose. That bound is the whole reason
-- the options are stored rather than re-derived: re-deriving them later would produce a
-- different list, because the diary has moved, and the reply would resolve against times
-- nobody was ever shown.
--
-- WHY IT EXPIRES. An offer with no end is a thread that stays open forever, and the
-- product would keep believing it is mid-negotiation with somebody who moved on in March.
-- =====================================

create table if not exists scheduling_requests (
  id                uuid primary key default gen_random_uuid(),
  company_id        uuid not null references companies(id) on delete cascade,

  contact_email     text not null,
  contact_name      text,
  purpose           text not null,
  duration_minutes  int  not null default 30,

  -- The times offered, as ISO 8601 UTC strings, exactly as they were put in the email.
  options           jsonb not null default '[]'::jsonb,
  timezone          text,

  status            text not null default 'pending_send',
  -- pending_send | offered | booked | declined | expired | handed_back
  --
  -- `pending_send` exists because the email may be waiting on the founder's approval, and
  -- during that wait nothing has been offered to anybody. A row that said `offered` while
  -- the message sat in an approval queue would have the reply matcher hunting for answers
  -- to a question never asked.

  round             int  not null default 1,
  -- How many times we have re-offered after a counter-proposal. Capped in code: a
  -- founder's contact being asked a fourth time about a coffee is not persistence, it is
  -- a bot they cannot turn off, and it is the founder's name on it.

  thread_id         text,
  message_id        text,
  -- So round two lands inside the same conversation. Null means start a new message -
  -- imperfect, and never wrong, which is the same trade `inbound_emails.thread_id` makes.

  chosen_slot       timestamptz,
  calendar_item_id  uuid references marketing_calendar_items(id) on delete set null,
  external_event_id text,

  created_by        text,
  handed_back_why   text,
  -- Why a person had to take over. Stored rather than inferred later, for the same reason
  -- `attention_reason` is: "why did this stall?" needs an answer from the row itself.

  expires_at        timestamptz not null,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now()
);

-- One live negotiation per contact per company. Two open offers to one person means
-- whichever they answer is a coin toss the company then has to honour - the same rule
-- InterviewInviteService.offer already enforces in code for candidates, here in the
-- schema because more than one code path can now create these.
create unique index if not exists scheduling_requests_one_open
  on scheduling_requests (company_id, lower(contact_email))
  where status in ('pending_send', 'offered');

-- The sweep's query: open rows for a company, oldest expiry first.
create index if not exists scheduling_requests_open
  on scheduling_requests (company_id, status, expires_at);

-- Matching an inbound message to the offer it answers, by who sent it.
create index if not exists scheduling_requests_contact
  on scheduling_requests (company_id, lower(contact_email), status);

comment on table scheduling_requests is
  'An open question about WHEN, and the times that were offered. Exists so a reply days '
  'later has something to resolve against - and so a reply can only ever pick a time that '
  'was actually put in front of the person.';
comment on column scheduling_requests.options is
  'The offered times as ISO 8601 UTC. A reply may only book a time from this list. Stored '
  'rather than re-derived: the diary moves, and a re-derived list would let a reply '
  'resolve against times nobody was shown.';
comment on column scheduling_requests.status is
  'pending_send | offered | booked | declined | expired | handed_back. pending_send means '
  'the email is still waiting on approval - nothing has been offered to anybody yet.';
comment on column scheduling_requests.round is
  'Re-offers after a counter-proposal. Capped in code - a fourth ask is a bot nobody can '
  'turn off, sent under the founder''s name.';
comment on column scheduling_requests.handed_back_why is
  'Why a person had to take over, in words, kept on the row so "why did this stall?" is '
  'answerable later without re-running anything.';

notify pgrst, 'reload schema';
