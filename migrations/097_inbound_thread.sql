-- =====================================
-- REPLYING INSIDE THE CONVERSATION, NOT BESIDE IT.
--
-- Step 5 works out which ADDRESS a reply leaves from, because a reply from the wrong
-- mailbox reads as a stranger answering. This is the same problem one level up: a reply
-- sent as a NEW message reads as somebody who never saw the original. It arrives under its
-- own heading, detached from what the customer wrote, and it is on them to work out what
-- it is about.
--
-- Gmail can reply into a thread - GMAIL_REPLY_TO_THREAD - and it needs the thread's id.
-- This is where that id lives once it is known.
--
-- WHY IT IS OFTEN NULL, AND WHY THAT IS FINE. A forwarded email reaches us through the
-- inbound provider, which knows nothing about Gmail. The original still sits in the
-- founder's own mailbox, so the id can be looked up - but only by an EXACT match on the
-- original's Message-ID, and most mail clients do not reproduce that header when they write
-- a forwarded block. So this fills in sometimes today, and always once mail is read from
-- the mailbox directly.
--
-- NEVER GUESSED. The tempting fallback is to search by sender and subject, which finds a
-- thread nearly always and the RIGHT thread only nearly always. A reply posted into the
-- wrong conversation is worse than a new message by a wide margin: it is visible to the
-- customer, it is wrong in a way that looks deliberate, and the mistake is delivered before
-- anyone can see it. Null means "start a new message", which is merely imperfect.
-- =====================================

alter table inbound_emails
  add column if not exists thread_id       text,
  add column if not exists thread_lookedup boolean not null default false;

comment on column inbound_emails.thread_id is
  'Gmail thread the customer''s message belongs to, so the reply lands inside their '
  'conversation. Null means we could not identify it exactly - the reply then goes as a '
  'new message, which is imperfect and never wrong.';
comment on column inbound_emails.thread_lookedup is
  'Whether the lookup has been attempted. Separate from thread_id because "not found" and '
  '"not looked for" are different, and without this the miss is retried on every pass - a '
  'network call per draft, forever, for a thread that does not exist.';

notify pgrst, 'reload schema';
