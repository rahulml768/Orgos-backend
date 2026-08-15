-- =====================================
-- WHICH CHAT WORKSPACE BELONGS TO WHICH COMPANY.
--
-- `app/messaging/links.py` has read and written this column since messaging was built. It
-- was never created. The write fails silently (an update matching nothing is not an error)
-- and the read is caught and logged at debug, so the whole thing degraded to the fallback
-- underneath it - "if exactly one company has Slack connected, it must be that one" - and
-- nobody noticed, because with one company that fallback is right.
--
-- It stops being right at two. The second workspace to connect Slack makes the count
-- ambiguous, `resolve_company_id` returns None rather than guessing, and BOTH companies
-- quietly lose Slack: no approval cards, no notifications, no error anywhere. The fallback
-- is correctly cautious; what it lacks is anything to be certain WITH.
--
-- So this is the column the code was always written against. With it, a link is a fact
-- about one company, and the count of other companies stops mattering.
--
-- NOT UNIQUE, deliberately. One Slack workspace serving two Zavorik AI companies is a real
-- arrangement - an agency running its own workspace and a client's - and a unique index
-- would make the second link fail at exactly the moment somebody set it up on purpose.
-- Resolution takes the first match; where that is genuinely ambiguous the answer is a
-- deliberate link, not a constraint that forbids the arrangement.
-- =====================================

alter table integrations
  add column if not exists external_workspace_id text;

comment on column integrations.external_workspace_id is
  'The platform''s own id for the workspace this integration lives in (a Slack team id, a '
  'Teams tenant id). What maps an inbound message or a button click back to one company. '
  'Null means never linked - resolution then falls back to "exactly one company has this '
  'platform connected", which is correct while that is true and unresolvable once it is not.';

create index if not exists integrations_workspace_link
  on integrations (provider, external_workspace_id)
  where external_workspace_id is not null;

notify pgrst, 'reload schema';
