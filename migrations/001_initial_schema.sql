-- =====================================
-- EXTENSIONS
-- =====================================

create extension if not exists pgcrypto;

-- =====================================
-- ROLES
-- =====================================

create table roles (
    id uuid primary key default gen_random_uuid(),
    name text not null unique,
    description text,
    created_at timestamptz default now()
);

-- =====================================
-- USERS PROFILE
-- =====================================

create table users_profile (
    id uuid primary key references auth.users(id) on delete cascade,
    first_name text,
    last_name text,
    phone_number text,
    is_email_verified boolean default false,
    is_phone_verified boolean default false,
    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

-- =====================================
-- COMPANIES
-- =====================================

create table companies (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id),
    name text not null,
    website text,
    industry text,
    description text,
    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

-- =====================================
-- COMPANY MEMBERS
-- =====================================

create table company_members (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    user_id uuid not null references auth.users(id) on delete cascade,
    role_id uuid not null references roles(id),
    invited_by uuid references auth.users(id),
    joined_at timestamptz default now(),
    created_at timestamptz default now(),
    unique(company_id, user_id)
);

-- =====================================
-- DEPARTMENTS
-- =====================================

create table departments (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    name text not null,
    status text not null default 'active',
    installed_at timestamptz default now(),
    created_at timestamptz default now()
);

-- =====================================
-- DEPARTMENT EMPLOYEES
-- =====================================

create table department_employees (
    id uuid primary key default gen_random_uuid(),
    department_id uuid not null references departments(id) on delete cascade,
    name text not null,
    role text not null,
    system_prompt text,
    is_active boolean default true,
    created_at timestamptz default now()
);

-- =====================================
-- INDEXES
-- =====================================

create index idx_companies_owner_id on companies(owner_id);
create index idx_company_members_company_id on company_members(company_id);
create index idx_company_members_user_id on company_members(user_id);
create index idx_departments_company_id on departments(company_id);
create index idx_department_employees_department_id on department_employees(department_id);

-- =====================================
-- INVITATIONS
-- =====================================

create table invitations (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    invited_by uuid not null references auth.users(id),
    email text not null,
    role_id uuid not null references roles(id),
    token uuid not null default gen_random_uuid() unique,
    status text not null default 'pending',
    expires_at timestamptz not null default now() + interval '7 days',
    accepted_at timestamptz,
    created_at timestamptz default now(),
    unique(company_id, email)
);

create index idx_invitations_company_id on invitations(company_id);
create index idx_invitations_token on invitations(token);
create index idx_invitations_email on invitations(email);

-- =====================================
-- MEMORIES
-- =====================================

create table memories (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    department_id uuid references departments(id) on delete set null,
    memory_type text not null,
    title text,
    content text not null,
    created_by text,
    created_at timestamptz default now()
);

create index idx_memories_company_id on memories(company_id);
create index idx_memories_department_id on memories(department_id);

-- =====================================
-- USER SESSIONS (active workspace)
-- =====================================

create table user_sessions (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade unique,
    active_company_id uuid not null references companies(id) on delete cascade,
    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

create index idx_user_sessions_user_id on user_sessions(user_id);
create index idx_user_sessions_company_id on user_sessions(active_company_id);

-- =====================================
-- DEFAULT ROLES
-- =====================================

insert into roles (name, description)
values
    ('owner', 'Company Owner'),
    ('admin', 'Company Administrator'),
    ('manager', 'Department Manager'),
    ('member', 'Regular Team Member');
