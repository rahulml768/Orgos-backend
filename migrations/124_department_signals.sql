-- A department notices something on its own, decides what to do about it, and remembers
-- that it decided.
--
-- The watchers (app/services/departments/watchers.py) are plain queries: no model runs
-- unless one of them finds something. When one does, the department's director is woken
-- with the facts, decides - ignore, fold into work already running, start something new,
-- or take it to Alex - and that decision is one row here.
--
-- The row is the memory that keeps this from becoming a noise machine. A watcher that runs
-- every half hour sees the same twelve quiet leads every half hour; without a record that
-- the director already looked at those twelve and chose, it would wake them every half
-- hour and start a new initiative each time. A signal is looked at again only when
-- something changed (a lead the last decision never saw) or the director's own recheck
-- date has come. The caps on how often a director may wake, and how much it may start in
-- a week, are counted from these rows too.

create table if not exists department_signals (
    id             uuid primary key default gen_random_uuid(),
    company_id     uuid not null references companies(id) on delete cascade,
    department     text not null,              -- the installed team's name, e.g. 'Sales'
    kind           text not null,              -- e.g. 'SALES_PIPELINE_STALE'

    -- What the watcher saw: the ids it was about (leads, for the stale-pipeline signal),
    -- and the facts the director was shown, exactly as shown.
    subject_ids    text[] not null default '{}',
    payload        jsonb not null default '{}',

    -- What the director decided, in their words. 'capped' is not theirs: it is the code
    -- refusing a new initiative past the weekly limit.
    decision       text not null
                   check (decision in ('ignore', 'existing', 'new', 'escalate', 'capped')),
    reason         text,
    acted_on       text[] not null default '{}',   -- the subset they chose to work
    initiative_id  uuid references initiatives(id) on delete set null,

    -- When the director wants to look at this again even if nothing new appears.
    recheck_after  timestamptz,
    -- Filled when the work it started has finished or stopped: 'done' | 'blocked' | 'failed'.
    outcome        text,
    outcome_note   text,

    created_at     timestamptz not null default now()
);

create index if not exists idx_department_signals_latest
    on department_signals(company_id, department, kind, created_at desc);

alter table department_signals enable row level security;


-- What the team is handed with a step, beyond its title: for a stalled-lead recovery, the
-- leads themselves - ids, companies, addresses on file. A title holds a name, not a list,
-- and a list retold by someone in between is how a lead id or an address gets dropped.
alter table initiative_steps add column if not exists brief text;

notify pgrst, 'reload schema';
