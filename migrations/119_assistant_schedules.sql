-- Founder reminders and bounded public-web watches. Backend access only.
create table if not exists assistant_schedules (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    kind text not null check (kind in ('reminder', 'watch')),
    title text not null,
    config jsonb not null default '{}',
    due_at timestamptz not null,
    expires_at timestamptz,
    status text not null default 'active' check (status in ('active', 'done', 'cancelled', 'failed')),
    lease_token uuid,
    lease_until timestamptz,
    failures integer not null default 0,
    last_result jsonb not null default '{}',
    last_error text,
    created_at timestamptz not null default now()
);
create index if not exists assistant_schedules_due on assistant_schedules(kind, due_at) where status = 'active';
alter table assistant_schedules enable row level security;
revoke all on assistant_schedules from anon, authenticated;
grant all on assistant_schedules to service_role;

create or replace function create_assistant_schedule(p_company_id uuid, p_kind text,
    p_title text, p_config jsonb, p_due timestamptz, p_expiry timestamptz)
returns setof assistant_schedules language plpgsql set search_path = public as $$
declare existing assistant_schedules; active_count integer;
begin
    perform pg_advisory_xact_lock(hashtextextended(p_company_id::text, 119));
    select * into existing from assistant_schedules where company_id = p_company_id
      and kind = p_kind and title = p_title and config = p_config and status = 'active'
      and expires_at is not distinct from p_expiry;
    if found then return next existing; return; end if;
    select count(*) into active_count from assistant_schedules where company_id = p_company_id
      and kind = p_kind and status = 'active';
    if active_count >= (case when p_kind = 'watch' then 20 else 100 end) then
        raise exception 'Active schedule limit reached';
    end if;
    return query insert into assistant_schedules(company_id, kind, title, config, due_at, expires_at)
        values(p_company_id, p_kind, p_title, p_config, p_due, p_expiry) returning *;
end;
$$;

create or replace function claim_assistant_schedule(p_kind text)
returns setof assistant_schedules language plpgsql set search_path = public as $$
declare chosen uuid;
begin
    update assistant_schedules set status = 'done', lease_token = null, lease_until = null
    where status = 'active' and expires_at <= now();
    update assistant_schedules set failures = failures + 1,
        status = case when failures >= 4 then 'failed' else 'active' end,
        last_error = 'Worker lease expired', lease_token = null, lease_until = null
    where kind = p_kind and status = 'active' and lease_until < now();
    select id into chosen from assistant_schedules
    where kind = p_kind and status = 'active' and due_at <= now()
      and (lease_until is null or lease_until < now())
    order by due_at limit 1 for update skip locked;
    if chosen is null then return; end if;
    return query update assistant_schedules set lease_token = gen_random_uuid(),
        lease_until = now() + interval '15 minutes' where id = chosen returning *;
end;
$$;

-- Delivery and advancing the due time share a transaction. A retry after a lost
-- response cannot duplicate a briefing, and cancellation invalidates the lease.
create or replace function finish_assistant_schedule(
    p_id uuid, p_company_id uuid, p_token uuid, p_body text,
    p_next timestamptz, p_result jsonb)
returns boolean language plpgsql set search_path = public as $$
declare job assistant_schedules; owner uuid;
begin
    select * into job from assistant_schedules where id = p_id and company_id = p_company_id
      and lease_token = p_token and lease_until > now() and status = 'active' for update;
    if not found then return false; end if;
    if job.expires_at is not null and job.expires_at <= now() then
        update assistant_schedules set status = 'done', lease_token = null, lease_until = null where id = p_id;
        return false;
    end if;
    if coalesce(p_body, '') <> '' then
        select owner_id into owner from companies where id = p_company_id;
        if owner is null then raise exception 'Company owner is unavailable'; end if;
        insert into daily_briefings(company_id, user_id, content, kind, subject_id)
        values(p_company_id, owner, p_body, case when job.kind = 'watch' then 'watch_alert' else 'personal_reminder' end, p_id);
    end if;
    update assistant_schedules set status = case when p_next is null then 'done' else 'active' end,
        due_at = coalesce(p_next, due_at), last_result = p_result, failures = 0, last_error = null,
        lease_token = null, lease_until = null where id = p_id;
    return true;
end;
$$;
revoke all on function claim_assistant_schedule(text) from public, anon, authenticated;
revoke all on function create_assistant_schedule(uuid,text,text,jsonb,timestamptz,timestamptz) from public, anon, authenticated;
grant execute on function create_assistant_schedule(uuid,text,text,jsonb,timestamptz,timestamptz) to service_role;
revoke all on function finish_assistant_schedule(uuid,uuid,uuid,text,timestamptz,jsonb) from public, anon, authenticated;
grant execute on function claim_assistant_schedule(text) to service_role;
grant execute on function finish_assistant_schedule(uuid,uuid,uuid,text,timestamptz,jsonb) to service_role;
notify pgrst, 'reload schema';
