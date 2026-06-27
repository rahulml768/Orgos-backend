-- =====================================
-- MEMORY LIFECYCLE LOG
-- Tracks compress / archive / delete runs
-- =====================================

create table memory_lifecycle_log (
    id                 uuid primary key default gen_random_uuid(),
    company_id         uuid references companies(id) on delete cascade,
    action             text not null,       -- compressed | archived | deleted
    memories_affected  int,
    compression_level  text,
    ran_at             timestamptz default now()
);

create index idx_memory_lifecycle_log_company_id on memory_lifecycle_log(company_id);
create index idx_memory_lifecycle_log_ran_at     on memory_lifecycle_log(ran_at);
