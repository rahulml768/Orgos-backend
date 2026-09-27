-- =====================================
-- PROMISES THE FOUNDER MADE, READ FROM WHAT THEY SENT.
--
-- Everything proactive so far starts from mail that ARRIVED: someone asked, something
-- broke, a report came back. The work a founder most often drops is the other kind - the
-- work they promised themselves. "I'll send the pricing comparison by Friday", written in
-- a reply at 11pm, is on nobody's list but the recipient's. Migration 115 reads the sent
-- folder for WHO we know and deliberately never reads a word of it. This is the separate
-- consent to read those words for one purpose: finding what the founder said they would
-- do, so Alex can prepare it before it is due.
--
-- WHY A SECOND FLAG AND NOT `sent_enabled`. That flag was agreed to for the relationship
-- graph only, and its migration promises that sent mail is never read for content.
-- Reusing it would widen an answer somebody already gave. So this is its own yes, off by
-- default, and turning it on also brings sent mail in (see GmailInboxSync._fetch).
-- =====================================

alter table gmail_sync_state
  add column if not exists commitments_enabled boolean not null default false,
  -- The sent folder's own first read. `backfill_done` belongs to the inbox pass and is
  -- normally true long before a workspace says yes to this, which would otherwise start
  -- the ledger with a one-day window and miss every promise made last week.
  add column if not exists sent_backfill_done boolean not null default false;

comment on column gmail_sync_state.commitments_enabled is
  'Read the SENT folder''s text to find promises the founder made, so Alex can prepare '
  'the work before it is due. Off by default; separate from sent_enabled.';

-- Each sent message is read for promises once. Set only after a successful read, so a
-- failed model call is retried by the next pass instead of silently skipped.
alter table inbound_emails
  add column if not exists commitments_read_at timestamptz;
create index if not exists inbound_emails_sent_unread_commitments
  on inbound_emails(company_id, received_at desc)
  where source = 'sent' and commitments_read_at is null;

-- What a promise read from mail needs beyond a chat follow-up: who it was made to, the
-- founder's exact words (so the ledger can be checked against the mail), the message it
-- came from, and a fingerprint so reading the same message twice records it once.
alter table commitments
  add column if not exists origin text,
  add column if not exists kind text,
  add column if not exists counterparty text,
  add column if not exists counterparty_name text,
  add column if not exists evidence text,
  add column if not exists source_email_id uuid,
  add column if not exists fingerprint text;
-- A full index, not a partial one: PostgREST's upsert names only columns, and Postgres
-- cannot infer a partial index from that. NULLs are distinct, so chat follow-ups (which
-- have no fingerprint) are unaffected.
create unique index if not exists commitments_company_fingerprint
  on commitments(company_id, fingerprint);
create index if not exists commitments_company_origin_open
  on commitments(company_id, origin, status);

-- A promise becomes prepared work through the same durable queue as mail and reports.
alter table proactive_work drop constraint if exists proactive_work_source_kind_check;
alter table proactive_work add constraint proactive_work_source_kind_check
  check (source_kind in ('inbox', 'report', 'commitment'));

-- Same claim semantics as 117, with one change: promises have their own daily budget and
-- go first. They are the founder's own obligations with a date on them; letting three
-- newsletters' worth of alerts use the day's budget first is how the Friday promise is
-- still unprepared on Friday. Five promises + three other jobs per rolling day.
create or replace function claim_proactive_work(p_company_id uuid)
returns setof proactive_work language plpgsql set search_path = public as $$
declare chosen proactive_work; recent_other integer; recent_promises integer;
begin
    perform pg_advisory_xact_lock(hashtextextended(p_company_id::text, 117));
    update proactive_work set status = case
        when status = 'researching' and attempts < 3 then 'pending'
        when status = 'delivering' and delivery_attempts < 5 then 'ready'
        else 'failed' end,
        reason = 'Worker lease expired', lease_token = null, lease_until = null
    where company_id = p_company_id and status in ('researching', 'delivering')
        and lease_until < now();
    if exists (select 1 from proactive_work where company_id = p_company_id
               and status in ('researching', 'delivering')) then return; end if;

    select * into chosen from proactive_work where company_id = p_company_id
        and status = 'ready' and delivery_attempts < 5 order by created_at limit 1;
    if found then
        return query update proactive_work set status = 'delivering',
            delivery_attempts = delivery_attempts + 1, lease_token = gen_random_uuid(),
            lease_until = now() + interval '20 minutes'
            where id = chosen.id returning *;
        return;
    end if;

    select count(*) filter (where source_kind <> 'commitment'),
           count(*) filter (where source_kind = 'commitment')
      into recent_other, recent_promises
      from proactive_work where company_id = p_company_id
        and started_at > now() - interval '24 hours';
    -- A retry (started within the day) is the same job and never counts twice.
    select * into chosen from proactive_work where company_id = p_company_id
        and status = 'pending' and attempts < 3
        and (started_at > now() - interval '24 hours'
             or (source_kind = 'commitment' and recent_promises < 5)
             or (source_kind <> 'commitment' and recent_other < 3))
        order by (source_kind = 'commitment') desc, created_at limit 1;
    if not found then return; end if;
    return query update proactive_work set status = 'researching', attempts = attempts + 1,
        started_at = now(), lease_token = gen_random_uuid(),
        lease_until = now() + interval '20 minutes'
        where id = chosen.id returning *;
end;
$$;
revoke all on function claim_proactive_work(uuid) from public, anon, authenticated;
grant execute on function claim_proactive_work(uuid) to service_role;
notify pgrst, 'reload schema';
