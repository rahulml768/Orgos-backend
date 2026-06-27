-- =====================================
-- MEMORIES
-- =====================================

create table if not exists memories (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    department_id uuid references departments(id) on delete set null,
    memory_type text not null,
    title text,
    content text not null,
    created_by text,
    created_at timestamptz default now()
);

create index if not exists idx_memories_company_id on memories(company_id);
create index if not exists idx_memories_department_id on memories(department_id);
