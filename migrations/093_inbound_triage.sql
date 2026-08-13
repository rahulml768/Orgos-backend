-- =====================================
-- WHAT A FORWARDED EMAIL IS, DECIDED ONCE.
--
-- Every email that arrives cannot go straight into expensive reasoning: most of what a
-- founder forwards needs a reply, but some of it is a bounce, an out-of-office, or a
-- newsletter forwarded by accident, and running the full understand-and-draft pass on
-- those costs real money to produce nothing.
--
-- So one cheap pass decides what this is, and everything downstream reads these columns
-- instead of re-reading the body and forming its own opinion. Typed columns rather than a
-- blob for exactly that reason: two steps that each parse the same prose will eventually
-- disagree about it.
--
-- WHY 'noise' MUST BE RARE HERE, AND WHY THAT IS NOT THE USUAL EMAIL PROBLEM. An inbox
-- filter starts from "most of this is junk". This is the opposite: a person read this
-- email and chose to forward it. They have already done the filtering, and the forward IS
-- the signal. So noise means the message is mechanically not a message - a bounce, an
-- auto-reply, a delivery notice - and never "a human wrote this and I judge it
-- unimportant". Get that backwards and Alex quietly ignores the things the founder
-- deliberately put in her hands, which is invisible: nothing errors, the email simply
-- never becomes anything.
--
-- triage_error EXISTS SO A FAILURE CANNOT LOOK LIKE A VERDICT. A model call that times out
-- must not leave a row that reads as 'noise' - that is a customer's email lost to a blip,
-- with nothing anywhere saying so. A failed triage keeps kind null, records why, and stays
-- eligible for the next sweep.
-- =====================================

alter table inbound_emails
  add column if not exists kind         text,
  add column if not exists asks_for     text,
  add column if not exists deadline     text,
  add column if not exists triaged_at   timestamptz,
  add column if not exists triage_error text;

comment on column inbound_emails.kind is
  'request | fyi | noise. Null means not triaged yet OR triage failed - see triage_error '
  'to tell those apart. Never guessed: an untriaged email is not a quiet one.';
comment on column inbound_emails.asks_for is
  'What the sender wants, in one line, in their terms. Null when nothing is being asked.';
comment on column inbound_emails.deadline is
  'Kept as the PHRASE that was used ("by Friday", "end of month"), not a date. Resolving '
  'it needs today''s date and the founder''s timezone, and a date resolved wrongly is worse '
  'than the words it replaced - it reads as certain.';
comment on column inbound_emails.triage_error is
  'Why the last attempt failed. Set alongside a null kind so a failure is visibly a '
  'failure rather than a verdict of "nothing here".';

-- The sweep's only query: what still needs looking at, oldest first, so a backlog is
-- worked through in the order it arrived.
create index if not exists inbound_emails_untriaged
  on inbound_emails (company_id, received_at)
  where kind is null;

notify pgrst, 'reload schema';
