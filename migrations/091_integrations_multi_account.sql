-- =====================================
-- MORE THAN ONE ACCOUNT PER PROVIDER.
--
-- `unique (company_id, provider)` (migration 011) said a company has one Gmail, one
-- Instagram, one LinkedIn. That is not what a company looks like. The smallest one has
-- rahul@ and info@; a brand has its own Instagram and the founder has theirs; LinkedIn
-- has a company page and a person. The constraint did not just limit a feature - it made
-- the question unaskable, so every caller downstream was written as though the answer
-- were obvious.
--
-- It surfaced on email: a customer writes to info@, the founder forwards it, and the
-- reply can only ever leave from whichever single account was connected. Sending a
-- customer's reply from a different address than they wrote to breaks the thread and
-- reads as though a stranger answered.
--
-- BACKWARDS COMPATIBLE ON PURPOSE. Existing rows become account_ref='' and
-- is_primary=true, and `get_by_company_and_provider` keeps returning ONE row - the
-- primary. That is what lets the sixteen call sites that assume a single account keep
-- working untouched: this migration adds a capability without changing an answer.
--
-- account_ref is NOT NULL DEFAULT '' rather than nullable, because Postgres treats NULLs
-- as distinct in a unique index - nullable would silently permit the exact duplicate rows
-- the old constraint existed to prevent.
-- =====================================

alter table integrations
  add column if not exists account_ref   text not null default '',
  add column if not exists account_label text,
  add column if not exists is_primary    boolean not null default true;

comment on column integrations.account_ref is
  'OPAQUE stable id of the account at the provider - the provider''s own account id where '
  'we have it (Google sub, IG account id), else the backend connection id. Never an email '
  'or a handle: those change, and worse, they are not one-to-one with the account. info@ '
  'and rahul@ are routinely the same Google account via send-as, so keying on the address '
  'would make two rows for one connection and leave no answer to "which connection sends '
  'as this address". Addresses live in config.addresses; this is the key, not the label. '
  'Never parse it. Empty string is the single account connected before multi-account.';
comment on column integrations.account_label is
  'What the founder calls it in the UI: "Rahul", "Brand IG". Display only.';
comment on column integrations.is_primary is
  'The one used when a caller does not name an account. Reads may default to it; anything '
  'that PUBLISHES or SENDS must name the account or ask - posting to the wrong Instagram '
  'is public and irreversible.';

alter table integrations
  drop constraint if exists integrations_company_provider_unique;

create unique index if not exists integrations_company_provider_account_unique
  on integrations (company_id, provider, account_ref);

-- Exactly one default per provider, enforced rather than trusted: two primaries would
-- make "which account did that email come from" depend on row order.
create unique index if not exists integrations_one_primary_per_provider
  on integrations (company_id, provider) where is_primary;

notify pgrst, 'reload schema';
