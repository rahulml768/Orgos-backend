-- =====================================
-- WHAT THE FOUNDER HAS ACTUALLY BEEN TOLD.
--
-- The filter sorts a mailbox into drop / hold / surface, and until now `surface` meant
-- "a script would print this if somebody ran it". Nobody runs a script every morning, so
-- in practice the whole pipeline ended in a pile nobody read - correctly sorted, and
-- invisible. This is the column that turns the last tier into something that arrives.
--
-- WHY A COLUMN AND NOT A DATE WINDOW. The obvious version of "put the new ones in the
-- digest" is `received_at > 24 hours ago`, and it is wrong in both directions. A digest
-- that fails to send - a model blip, a truncated run, the founder's Slack down - takes
-- that day's customer emails with it, permanently, because tomorrow's window has already
-- moved past them. And a digest that runs twice in a window repeats itself, which teaches
-- the founder that the list is stale and can be skimmed. Neither failure announces itself.
--
-- So this records the fact rather than inferring it: null means nobody has been told yet,
-- whatever happened yesterday. An email waits until it has actually been delivered to a
-- person, however many attempts that takes.
--
-- WRITTEN AFTER DELIVERY, NEVER BEFORE. `run_for_company` marks these only once the digest
-- has reached Slack, the dashboard and the founder's mail - the same point it marks its own
-- daily run. Marking at the moment the digest is COMPOSED would mean a run that dies
-- between writing and sending has silently consumed the emails it was carrying: they read
-- as shown, and no future digest will ever mention them again. That is this feature's worst
-- possible failure - a customer email that the system believes it delivered - and it is
-- unrecoverable and invisible, which is why the write is at the very end.
--
-- HOLD AND DROP ARE NEVER MARKED. Only what was surfaced is ever recorded as shown, so
-- `scripts/inbox_held.py` keeps reading the same held list it always did. A held message is
-- not shown, and this column must never be able to claim it was.
-- =====================================

alter table inbound_emails
  add column if not exists shown_at timestamptz;

comment on column inbound_emails.shown_at is
  'When this message was actually delivered to the founder inside a digest. Null means '
  'they have not been told yet - including after a digest that failed to send, which is '
  'the point: a failed delivery must leave the email waiting, not consume it. Set only '
  'after the digest has reached them, never when it is composed.';

-- The digest's queue: surfaced, and nobody has been told. Partial on both conditions
-- because this is a handful of rows out of everything a mailbox has ever produced - on the
-- measured inbox, 31 out of 444.
create index if not exists inbound_emails_unshown
  on inbound_emails (company_id, attention_at)
  where attention = 'surface' and shown_at is null;

notify pgrst, 'reload schema';
