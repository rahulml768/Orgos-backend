-- One row per file kept in S3. The bytes live in the bucket; this is the index of who owns what.
-- Written by app/repositories/file_repository.py. Run once in the Supabase SQL editor.
create table if not exists files (
  id           uuid primary key default gen_random_uuid(),
  created_at   timestamptz not null default now(),
  ready_at     timestamptz,                  -- set when the upload was confirmed against S3
  deleted_at   timestamptz,
  company_id   uuid not null references companies(id) on delete cascade,
  area         text not null,                -- documents | assets | tasks | candidates | brand | deliverables
  owner_id     text not null,                -- what it belongs to inside the area (a task id, a candidate id...)
  s3_key       text not null unique,
  filename     text not null,
  content_type text not null,
  size_bytes   bigint not null default 0,
  status       text not null default 'pending' check (status in ('pending', 'ready')),
  uploaded_by  uuid
);

create index if not exists files_owner on files (company_id, area, owner_id) where deleted_at is null;
create index if not exists files_pending on files (created_at) where status = 'pending';

-- Only the backend (service role) reads or writes this.
alter table files enable row level security;
