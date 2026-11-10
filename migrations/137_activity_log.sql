-- The workspace's activity log: one row per thing that happened, written when it happens.
-- Run once in the Supabase SQL editor. Safe to run again.
--
-- The Activity page used to be assembled from other tables (tasks, approvals, invitations),
-- which can only report what those tables happen to keep. This is the record itself: the
-- actions are a closed list (an enum), each row says who did it, to what, and in which
-- department, and the page reads straight from it.

do $$
begin
    create type activity_action as enum (
        'task_created', 'task_status_changed', 'task_completed',
        'approval_requested', 'approval_approved', 'approval_rejected',
        'member_invited', 'member_joined', 'invitation_cancelled',
        'department_installed', 'department_removed',
        'document_created', 'document_moved', 'folder_created',
        'step_completed', 'step_blocked',
        'integration_connected', 'integration_disconnected'
    );
exception when duplicate_object then null;
end $$;

create table if not exists activity_log (
    id            uuid primary key default gen_random_uuid(),
    company_id    uuid not null references companies(id) on delete cascade,
    department_id uuid references departments(id) on delete set null,
    actor_type    text not null default 'system' check (actor_type in ('human', 'agent', 'system')),
    actor_id      text,
    actor_name    text,
    action        activity_action not null,
    entity_type   text,
    entity_id     text,
    entity_title  text,
    metadata      jsonb not null default '{}',
    created_at    timestamptz not null default now()
);

create index if not exists idx_activity_log_company on activity_log(company_id, created_at desc);
create index if not exists idx_activity_log_department on activity_log(department_id, created_at desc);
create index if not exists idx_activity_log_entity on activity_log(entity_type, entity_id, created_at desc);

-- Same stance as the rest of the schema (see 134): only the backend's service role reads this.
alter table activity_log enable row level security;

-- ── Backfill: what the workspace already holds, so the page is not empty on day one ──

insert into activity_log (company_id, department_id, actor_type, actor_name, action, entity_type, entity_id, entity_title, created_at)
select t.company_id, t.department_id, 'agent', coalesce(t.created_by, t.assigned_to), 'task_created', 'task', t.id::text, t.title, t.created_at
from tasks t
where not exists (select 1 from activity_log a where a.action = 'task_created' and a.entity_type = 'task' and a.entity_id = t.id::text);

insert into activity_log (company_id, department_id, actor_type, actor_name, action, entity_type, entity_id, entity_title, created_at)
select p.company_id, p.department_id, 'agent', p.created_by, 'approval_requested', 'approval', p.id::text, p.title, p.created_at
from approvals p
where not exists (select 1 from activity_log a where a.action = 'approval_requested' and a.entity_type = 'approval' and a.entity_id = p.id::text);

insert into activity_log (company_id, department_id, actor_type, action, entity_type, entity_id, entity_title, created_at)
select p.company_id, p.department_id, 'human',
       case p.status when 'approved' then 'approval_approved'::activity_action else 'approval_rejected'::activity_action end,
       'approval', p.id::text, p.title, p.reviewed_at
from approvals p
where p.reviewed_at is not null and p.status in ('approved', 'rejected')
  and not exists (select 1 from activity_log a where a.action in ('approval_approved', 'approval_rejected') and a.entity_type = 'approval' and a.entity_id = p.id::text);

insert into activity_log (company_id, department_id, actor_type, action, entity_type, entity_id, entity_title, created_at)
select i.company_id, i.department_id, 'human', 'member_invited', 'invitation', i.id::text, i.email, i.created_at
from invitations i
where not exists (select 1 from activity_log a where a.action = 'member_invited' and a.entity_type = 'invitation' and a.entity_id = i.id::text);

insert into activity_log (company_id, department_id, actor_type, actor_name, action, entity_type, entity_id, entity_title, created_at)
select i.company_id, i.department_id, 'human', i.email, 'member_joined', 'invitation', i.id::text, i.email, i.accepted_at
from invitations i
where i.accepted_at is not null
  and not exists (select 1 from activity_log a where a.action = 'member_joined' and a.entity_type = 'invitation' and a.entity_id = i.id::text);
