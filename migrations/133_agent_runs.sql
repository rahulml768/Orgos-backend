-- One row per tool an agent ran. Written by app/services/observability/agent_runs.py.
-- Run once in the Supabase SQL editor.
create table if not exists agent_runs (
  id          bigint generated always as identity primary key,
  created_at  timestamptz not null default now(),
  company_id  uuid not null,
  run_id      text,
  session_id  text,
  agent_role  text,
  agent_name  text,
  depth       int  not null default 0,
  tool        text not null,
  target_role text,          -- delegations: who the work was handed to
  detail      text,          -- delegations: the brief, cut short
  ok          boolean not null,
  duration_ms int  not null default 0,
  error       text
);

create index if not exists agent_runs_company_time on agent_runs (company_id, created_at desc);
create index if not exists agent_runs_run on agent_runs (run_id);
create index if not exists agent_runs_failures on agent_runs (created_at desc) where ok = false;

-- Only the backend (service role) reads or writes this.
alter table agent_runs enable row level security;
