-- Routines: recurring work a founder approves once, run by any number of workers through leases.

create table if not exists routines (
    id           uuid primary key default gen_random_uuid(),
    company_id   uuid not null references companies(id) on delete cascade,
    title        text not null check (char_length(title) between 1 and 120),
    brief        text not null check (char_length(brief) between 1 and 10000),
    team         text,
    cadence      text not null check (cadence in ('daily', 'weekly', 'monthly')),
    weekday      smallint check (weekday between 0 and 6),          -- 0 = Monday
    month_day    smallint check (month_day between 1 and 28),       -- 28 so every month has it
    run_at       time not null,
    timezone     text not null,
    status       text not null default 'active'
                 check (status in ('pending', 'active', 'paused', 'cancelled', 'failed')),  -- pending = waiting for the one start approval
    next_run_at  timestamptz not null,
    last_run_at  timestamptz,
    failures     int not null default 0,
    last_error   text,
    lease_token  uuid,
    lease_until  timestamptz,
    created_by   uuid,
    created_at   timestamptz not null default now(),
    updated_at   timestamptz not null default now(),
    check (cadence <> 'weekly' or weekday is not null),
    check (cadence <> 'monthly' or month_day is not null)
);

-- Workers scan only what is due; the partial index keeps that scan small at any size.
create index if not exists routines_due on routines(next_run_at) where status = 'active';
create index if not exists routines_company on routines(company_id, status);
-- One live routine per title per company: a repeated ask updates nothing twice.
create unique index if not exists routines_one_title
    on routines(company_id, lower(title)) where status in ('pending', 'active', 'paused');

create table if not exists routine_runs (
    id             uuid primary key default gen_random_uuid(),
    routine_id     uuid not null references routines(id) on delete cascade,
    company_id     uuid not null references companies(id) on delete cascade,
    scheduled_for  timestamptz not null,
    worker         text,
    status         text not null default 'running'
                   check (status in ('running', 'done', 'blocked', 'failed')),
    summary        text,
    needs_founder  text,
    approvals      jsonb not null default '[]'::jsonb,            -- held for the founder (spending)
    went_out       jsonb not null default '[]'::jsonb,            -- released under the standing approval
    started_at     timestamptz not null default now(),
    finished_at    timestamptz,
    -- One run per occurrence, whichever worker gets there: a lost lease cannot run it twice.
    unique (routine_id, scheduled_for)
);
create index if not exists routine_runs_company on routine_runs(company_id, started_at desc);

-- Creating checks the cap inside the same transaction, so parallel asks cannot exceed it.
create or replace function create_routine(
    p_company_id uuid, p_title text, p_brief text, p_team text, p_cadence text,
    p_weekday smallint, p_month_day smallint, p_run_at time, p_timezone text,
    p_next timestamptz, p_created_by uuid, p_max_active int, p_status text)
returns setof routines language plpgsql set search_path = public as $$
declare live int;
begin
    perform pg_advisory_xact_lock(hashtext('routines:' || p_company_id::text));
    select count(*) into live from routines
    where company_id = p_company_id and status in ('pending', 'active', 'paused');
    if p_status not in ('pending', 'active') then
        raise exception 'Routine must start pending or active';
    end if;
    if live >= p_max_active then
        raise exception 'Routine limit reached';
    end if;
    return query insert into routines(company_id, title, brief, team, cadence, weekday,
        month_day, run_at, timezone, next_run_at, created_by, status)
    values (p_company_id, p_title, p_brief, p_team, p_cadence, p_weekday, p_month_day,
        p_run_at, p_timezone, p_next, p_created_by, p_status)
    returning *;
end;
$$;

-- Claim one due routine for one worker; SKIP LOCKED lets any number of workers share the queue.
create or replace function claim_due_routine(p_lease_seconds int)
returns setof routines language plpgsql set search_path = public as $$
declare chosen uuid;
begin
    -- A worker that died mid-run frees its routine and counts as a failure.
    update routines set failures = failures + 1,
        status = case when failures + 1 >= 3 then 'failed' else 'active' end,
        last_error = 'Worker lease expired', lease_token = null, lease_until = null,
        updated_at = now()
    where status = 'active' and lease_until < now();
    select id into chosen from routines
    where status = 'active' and next_run_at <= now()
      and (lease_until is null or lease_until < now())
    order by next_run_at limit 1 for update skip locked;
    if chosen is null then return; end if;
    return query update routines set lease_token = gen_random_uuid(),
        lease_until = now() + make_interval(secs => p_lease_seconds), updated_at = now()
    where id = chosen returning *;
end;
$$;

-- A long run keeps its lease alive; a false return means the worker lost it and must stop.
create or replace function extend_routine_lease(p_id uuid, p_token uuid, p_lease_seconds int)
returns boolean language plpgsql set search_path = public as $$
begin
    update routines set lease_until = now() + make_interval(secs => p_lease_seconds)
    where id = p_id and lease_token = p_token and status = 'active';
    return found;
end;
$$;

-- Finishing advances the schedule and releases the lease in one step, only for the lease holder.
create or replace function finish_routine(
    p_id uuid, p_token uuid, p_next timestamptz, p_ok boolean, p_error text)
returns boolean language plpgsql set search_path = public as $$
declare job routines;
begin
    select * into job from routines where id = p_id and lease_token = p_token for update;
    if not found then return false; end if;
    update routines set
        next_run_at = p_next,
        last_run_at = now(),
        failures    = case when p_ok then 0 else job.failures + 1 end,
        status      = case when job.status <> 'active' then job.status
                           when not p_ok and job.failures + 1 >= 3 then 'failed'
                           else 'active' end,
        last_error  = case when p_ok then null else left(p_error, 300) end,
        lease_token = null, lease_until = null, updated_at = now()
    where id = p_id;
    return true;
end;
$$;

alter table routines enable row level security;
alter table routine_runs enable row level security;

revoke all on function create_routine(uuid,text,text,text,text,smallint,smallint,time,text,timestamptz,uuid,int,text) from public, anon, authenticated;
revoke all on function claim_due_routine(int) from public, anon, authenticated;
revoke all on function extend_routine_lease(uuid,uuid,int) from public, anon, authenticated;
revoke all on function finish_routine(uuid,uuid,timestamptz,boolean,text) from public, anon, authenticated;
grant execute on function create_routine(uuid,text,text,text,text,smallint,smallint,time,text,timestamptz,uuid,int,text) to service_role;
grant execute on function claim_due_routine(int) to service_role;
grant execute on function extend_routine_lease(uuid,uuid,int) to service_role;
grant execute on function finish_routine(uuid,uuid,timestamptz,boolean,text) to service_role;
notify pgrst, 'reload schema';
