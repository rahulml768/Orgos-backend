-- Comments on a piece of work (a workspace is a task). Written by app/repositories/work_comment_repository.py.
-- Run once in the Supabase SQL editor.
create table if not exists work_comments (
  id          uuid primary key default gen_random_uuid(),
  created_at  timestamptz not null default now(),
  edited_at   timestamptz,
  deleted_at  timestamptz,                 -- soft delete: the thread keeps its shape
  company_id  uuid not null references companies(id) on delete cascade,
  task_id     uuid not null,               -- the work item the comment is on
  author_id   uuid not null,
  author_name text not null,
  body        text not null check (char_length(body) between 1 and 4000)
);

create index if not exists work_comments_thread on work_comments (company_id, task_id, created_at);

-- Only the backend (service role) reads or writes this.
alter table work_comments enable row level security;
