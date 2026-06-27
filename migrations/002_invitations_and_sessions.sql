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
