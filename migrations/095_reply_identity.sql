-- =====================================
-- WHICH ADDRESS THE REPLY LEAVES FROM.
--
-- A customer wrote to info@. The reply has to come back from info@, or their thread breaks
-- and a stranger appears to be answering a conversation they were never part of. That is
-- not a formatting detail - it is whether the customer recognises the reply at all.
--
-- Step 3 found which mailbox they wrote to (original_to). This is the answer to the next
-- question: which connected account can act as that address, and is that even possible.
-- Three outcomes, and they are genuinely different:
--
--   resolved    an account claims this address - reply_from and reply_account_ref set
--   ask         nothing claims it - the founder is asked, and nothing is sent meanwhile
--   n/a         nothing to resolve (no original_to, or nobody is replying to this)
--
-- WHY IT IS STORED RATHER THAN WORKED OUT AT SEND TIME. The founder approves a draft, and
-- what they approve must be what goes out - including who it comes from. Deciding that
-- again at send time means the address can change between the approval and the send, and
-- the founder would have approved something else.
-- =====================================

alter table inbound_emails
  add column if not exists reply_from        text,
  add column if not exists reply_account_ref text,
  add column if not exists identity_status   text;

comment on column inbound_emails.reply_from is
  'The address this reply must be sent FROM - normally the same mailbox the customer '
  'wrote to. Set once, before the founder is shown a draft, so what they approve is what '
  'is sent.';
comment on column inbound_emails.reply_account_ref is
  'Which connected account can act as reply_from (integrations.account_ref). Empty string '
  'is the single account connected before multi-account, not "unknown".';
comment on column inbound_emails.identity_status is
  'resolved | ask | n/a. Null means not looked at yet. "ask" is a hold, not a failure: '
  'the founder has been asked and nothing goes out until they answer.';

create index if not exists inbound_emails_needs_identity
  on inbound_emails (company_id, received_at)
  where identity_status is null;

notify pgrst, 'reload schema';
