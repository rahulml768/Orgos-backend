-- =====================================
-- WHICH MAILBOX IT COMES FROM, AND WHICH DAYS WERE ASKED FOR.
--
-- Two things a scheduling conversation has to remember and did not.
--
-- THE ADDRESS. A workspace can have more than one Gmail connected - a personal one and a
-- work one is the ordinary case - and until now the send resolved to whichever came back
-- first. It happened to be the right one, which is worse than it being wrong: nothing was
-- choosing, and nothing was saying so. The founder was never told which of their addresses
-- had written to somebody on their behalf.
--
-- And it must not be re-decided later. `inbound_emails` already learned this the hard way:
-- the account that sends has to be the one settled when the conversation opened, because
-- a second message from a different address, mid-thread, reads as a stranger joining in.
-- So it is stored on the row, once, and every later message in that conversation - the
-- re-offer, the confirmation - is sent as the same account or not at all.
--
-- THE WINDOW. "Is she free tomorrow?" is a bounded question and the bounds were thrown
-- away the moment the first offer went out. So when the other person countered, the
-- re-offer reached for the working week generally and came back with next Tuesday - which
-- answers a question nobody asked. Kept here so round two means what round one meant.
--
-- Both are nullable and both mean something specific when null: no address was settled
-- (send as whatever is primary, and say so), and no window was asked for (offer from the
-- working week generally, which is correct for "set up a coffee with Sarah").
-- =====================================

alter table scheduling_requests
  add column if not exists reply_account_ref text,
  add column if not exists reply_from        text,
  add column if not exists window_from       date,
  add column if not exists window_to         date;

comment on column scheduling_requests.reply_account_ref is
  'The connected account this conversation sends as, settled when the first offer went '
  'out and never re-decided. Null means none was settled - the send falls back to the '
  'workspace primary and the founder is told that is what happened.';
comment on column scheduling_requests.reply_from is
  'The address that account sends as, kept for showing the founder. Display only - '
  'reply_account_ref is what the send is actually keyed on.';
comment on column scheduling_requests.window_from is
  'The earliest day the founder asked for, if they bounded it. Null means unbounded.';
comment on column scheduling_requests.window_to is
  'The latest day the founder asked for. Null means unbounded - a floor with no ceiling '
  'turns "tomorrow" into "tomorrow onwards", which is a different question.';

notify pgrst, 'reload schema';
