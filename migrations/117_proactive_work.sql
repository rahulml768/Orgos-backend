-- Durable, internal work prepared from connected evidence. Service-only access;
-- authenticated UI requests go through the company-scoped backend endpoint.
create table if not exists proactive_work (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    source_key text not null,
    source_kind text not null check (source_kind in ('inbox', 'report')),
    source jsonb not null,
    status text not null default 'pending' check (status in
        ('pending', 'researching', 'ready', 'delivering', 'delivered', 'ignored', 'failed')),
    title text,
    summary text,
    markdown text,
    artifacts jsonb not null default '[]',
    delivery jsonb not null default '{}',
    reason text,
    attempts integer not null default 0,
    delivery_attempts integer not null default 0,
    lease_token uuid,
    lease_until timestamptz,
    started_at timestamptz,
    completed_at timestamptz,
    created_at timestamptz not null default now(),
    unique (company_id, source_key)
);
create index if not exists proactive_work_queue on proactive_work(company_id, status, created_at);
alter table proactive_work enable row level security;
revoke all on proactive_work from anon, authenticated;
grant all on proactive_work to service_role;

-- Serialize claims per company, including across heartbeat processes. Only the
-- research phase runs a model, and it has a read-only toolset, so an expired
-- lease may safely retry. Saves are conditional on the token held by the worker.
create or replace function claim_proactive_work(p_company_id uuid)
returns setof proactive_work language plpgsql set search_path = public as $$
declare chosen proactive_work; recent integer;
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

    select count(*) into recent from proactive_work where company_id = p_company_id
        and started_at > now() - interval '24 hours';
    -- At most three new research jobs per rolling day. A retry is the same job.
    select * into chosen from proactive_work where company_id = p_company_id
        and status = 'pending' and attempts < 3
        and (recent < 3 or started_at > now() - interval '24 hours')
        order by created_at limit 1;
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
