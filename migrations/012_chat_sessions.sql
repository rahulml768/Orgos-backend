create table chat_sessions (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    title text not null default 'New Chat',
    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

create table chat_messages (
    id uuid primary key default gen_random_uuid(),
    session_id uuid not null references chat_sessions(id) on delete cascade,
    role text not null check (role in ('user', 'assistant')),
    content text not null,
    metadata jsonb default '{}'::jsonb,
    created_at timestamptz default now()
);

create index idx_chat_sessions_company on chat_sessions(company_id);
create index idx_chat_messages_session on chat_messages(session_id);
