-- A workspace opts into an existing provider campaign once. The provider owns
-- message steps, timing, unsubscribe handling and stop-on-reply.
create table if not exists sales_automation (
    company_id uuid primary key references companies(id) on delete cascade,
    enabled boolean not null default false,
    provider text not null check (provider in ('gmail', 'instantly', 'lemlist', 'reply_io', 'apollo')),
    campaign_id text not null check (length(trim(campaign_id)) > 0),
    sources text[] not null default array['form', 'manual', 'social'],
    include_qualified boolean not null default true,
    enabled_at timestamptz not null default now(),
    sender_email text,
    account_ref text,
    steps jsonb not null default '[]'
);

create table if not exists sales_enrollments (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    lead_id uuid not null references leads(id) on delete cascade,
    provider text not null,
    campaign_id text not null,
    status text not null default 'pending'
        check (status in ('pending', 'processing', 'enrolled', 'completed', 'skipped', 'needs_review')),
    step_index integer not null default 0,
    next_send_at timestamptz not null default now(),
    first_sent_at timestamptz,
    settings jsonb not null default '{}',
    last_error text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique(company_id, lead_id)
);
create index if not exists sales_enrollments_pending
    on sales_enrollments(created_at) where status = 'pending';

-- One INSERT catches every capture path, including social and contact enrichment.
-- A unique constraint arbitrates concurrent ticks and repeated form submissions.
create or replace function queue_sales_enrollments() returns integer
language plpgsql security definer set search_path = public as $$
declare inserted integer;
begin
    insert into sales_enrollments(company_id, lead_id, provider, campaign_id, settings)
    select l.company_id, l.id, a.provider, a.campaign_id,
           jsonb_build_object('steps', a.steps, 'sender_email', a.sender_email,
                              'account_ref', a.account_ref)
    from leads l join sales_automation a on a.company_id = l.company_id
    where a.enabled and not coalesce(l.do_not_contact, false)
      and l.email is not null and l.email like '%@%.%'
      and l.email_verified is distinct from false
      and ((l.status = 'new' and l.source = any(a.sources)
            and l.captured_at >= a.enabled_at)
        or (a.include_qualified and l.status = 'qualified' and l.email_verified = true))
    on conflict (company_id, lead_id) do nothing;
    get diagnostics inserted = row_count;
    return inserted;
end;
$$;

alter table sales_automation enable row level security;
alter table sales_enrollments enable row level security;
grant all on sales_automation, sales_enrollments to service_role;
revoke all on function queue_sales_enrollments() from public, anon, authenticated;
grant execute on function queue_sales_enrollments() to service_role;
notify pgrst, 'reload schema';
