create table if not exists department_tools (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    department_id uuid not null references departments(id) on delete cascade,
    provider text not null,
    created_at timestamptz default now(),
    unique (department_id, provider)
);

create index if not exists idx_department_tools_company on department_tools(company_id);
create index if not exists idx_department_tools_department on department_tools(department_id);
