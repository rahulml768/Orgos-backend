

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
