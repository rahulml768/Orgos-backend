-- =====================================
-- THE SECOND DOOR.
--
-- Everything in inbound_emails so far arrived because a founder forwarded it. That single
-- fact is the whole security model: `InboundEmailService` accepts an email only if the
-- SENDER is a member of the workspace, because the address is public and anyone who has
-- seen it can post to it. The forward is the permission.
--
-- Reading the mailbox directly has no such fact available. The sender is the customer - a
-- stranger, by definition - so the membership check is not merely unnecessary there, it is
-- meaningless. Which is exactly why this is a SECOND door and not a loosened first one:
-- weaken `receive()` to let inbox mail through and the forwarding address becomes something
-- any stranger can post into. Two doors, two locks:
--
--   forward   the sender must be a member of this workspace
--   inbox     the mailbox belongs to this workspace, and the workspace said yes to reading
--
-- `source` IS NOT DECORATION. Three things read it:
--   - the sweeps, which process forwards and deliberately leave inbox rows alone until the
--     filter exists (see below)
--   - triage, whose prompt is the opposite in each case - a forward was chosen by a human
--     and is therefore worth attention, while most of an inbox is not
--   - anyone asking later how much of this Alex was handed versus how much she went and got
--
-- WHY THE SWEEPS MUST IGNORE INBOX ROWS AT FIRST. Triage, extract, identity and reply all
-- select on "not done yet". Point a mailbox at that and every newsletter becomes a model
-- call, and some of them become drafted replies waiting for a founder's approval. So rows
-- land here and stop, on purpose, until there are real numbers to build a filter from -
-- which is the point of the first pass: to find out what an inbox actually looks like
-- rather than to guess.
--
-- rfc_message_id EXISTS FOR ONE FAILURE. A customer writes to info@; the founder forwards
-- it AND the mailbox sync picks up the original. Gmail's id and Postmark's id are different
-- strings, so the existing unique index sees two unrelated rows - and the customer gets two
-- replies to one email. The RFC Message-ID is the same in both, because it is the id the
-- sending mail server stamped on the message itself.
-- =====================================

alter table inbound_emails
  add column if not exists source          text not null default 'forward',
  add column if not exists rfc_message_id  text;

comment on column inbound_emails.source is
  'forward | inbox. How this message reached us, and therefore which admission rule let it '
  'in and which triage prompt applies. Defaults to forward because every row that predates '
  'this column got here by being forwarded.';
comment on column inbound_emails.rfc_message_id is
  'The Message-ID the sending server stamped on the message. Stable across every route it '
  'reaches us by, which is what stops one customer email becoming two rows - and two '
  'replies - when it is both forwarded and read from the mailbox.';

-- One reply per actual message, whichever door it came through. Partial, because the id is
-- often unknowable on the forward path: mail clients do not reproduce Message-ID when they
-- write a forwarded block, and a NULL must not collide with another NULL.
create unique index if not exists inbound_emails_rfc_unique
  on inbound_emails (company_id, rfc_message_id)
  where rfc_message_id is not null;

create index if not exists inbound_emails_source_received
  on inbound_emails (company_id, source, received_at desc);

-- =====================================
-- WHERE THE MAILBOX SYNC KEEPS ITS PLACE.
--
-- Gmail hands out changes since a `historyId` rather than a date, so the cursor is the sync.
-- Lose it and the choice is between re-reading everything and missing whatever arrived in
-- between; keep it and each pass costs one call.
--
-- `enabled` IS THE CONSENT, AND IT IS THE POINT OF THIS TABLE. Composio's Gmail toolkit
-- asks for https://mail.google.com - full mailbox access, including delete - and a founder
-- granted it in order to SEND an email. They did not agree to have their inbox read, and
-- the OAuth screen is not where they would have understood that they were. So reading is
-- off until a row here says otherwise, per workspace, revocable by deleting it. The scope
-- being available is not the same as having asked.
-- =====================================

create table if not exists gmail_sync_state (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,

    -- Which connected account. Empty string is the single account connected before
    -- multi-account existed - the same convention integrations.account_ref uses.
    account_ref text not null default '',

    -- Off until a person turns it on. See above.
    enabled boolean not null default false,

    -- Gmail's cursor. Null until the first backfill has run.
    history_id text,

    -- The first pass reads a bounded window rather than the whole mailbox: old mail is not
    -- actionable and reading years of it costs real money to produce nothing.
    backfill_done boolean not null default false,
    backfill_days int not null default 7,

    -- What the founder agreed to have read. 'inbox' is everything that arrives; a label
    -- lets them hand over one shelf instead of the room.
    scope_label text,

    last_synced_at timestamptz,
    last_error     text,
    created_at     timestamptz not null default now()
);

create unique index if not exists gmail_sync_state_account
  on gmail_sync_state (company_id, account_ref);

comment on table gmail_sync_state is
  'Per-workspace mailbox reading: whether it was agreed to, and where Gmail''s history '
  'cursor has got to. No row, or enabled = false, means nothing is read.';
comment on column gmail_sync_state.history_id is
  'Gmail''s change cursor. Gmail expires history after roughly a week, so a rejected '
  'cursor is not an error - it means re-list the window and start again from a fresh one.';

notify pgrst, 'reload schema';
