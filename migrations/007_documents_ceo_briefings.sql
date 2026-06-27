-- =====================================
-- COMPANY DOCUMENTS
-- CEO reads uploaded files to answer questions
-- =====================================

create table company_documents (
    id            uuid primary key default gen_random_uuid(),
    company_id    uuid not null references companies(id) on delete cascade,
    department_id uuid references departments(id) on delete set null,

    name          text not null,
    file_type     text not null,          -- pdf, docx, txt
    file_url      text not null,          -- supabase storage path
    file_size     integer,
    category      text,                   -- sop, brand, product, etc.

    extracted_text text,                  -- raw text from file
    summary        text,                  -- ai-generated summary
    embedding      vector(1536),          -- semantic search (pgvector)

    status        text not null default 'processing',  -- processing | ready | error
    uploaded_by   uuid references users_profile(id) on delete set null,
    created_at    timestamptz default now()
);

create index idx_documents_company_id   on company_documents(company_id);
create index idx_documents_department_id on company_documents(department_id);
create index idx_documents_status        on company_documents(company_id, status);
-- HNSW works on empty tables; IVFFlat (lists=100) fails until enough rows exist.
create index if not exists idx_documents_embedding
    on company_documents using hnsw (embedding vector_cosine_ops);

-- =====================================
-- CEO CONVERSATIONS
-- Every chat saved; memory + doc refs tracked
-- =====================================

create table ceo_conversations (
    id         uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    user_id    uuid not null references users_profile(id) on delete cascade,

    role       text not null,           -- user | assistant
    content    text not null,

    -- Sources used in this turn
    memory_ids   uuid[],                -- memories referenced
    document_ids uuid[],                -- documents referenced

    -- Quality signals
    confidence text,                    -- high | medium | low | none
    verified   boolean default false,   -- hallucination check flag

    -- Threading (groups a conversation session)
    thread_id  uuid,

    created_at timestamptz default now()
);

create index idx_ceo_conv_company_id on ceo_conversations(company_id);
create index idx_ceo_conv_user_id    on ceo_conversations(user_id);
create index idx_ceo_conv_thread_id  on ceo_conversations(thread_id);

-- =====================================
-- DAILY BRIEFINGS
-- 10 AM email with open/click tracking
-- =====================================

create table daily_briefings (
    id         uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    user_id    uuid not null references users_profile(id) on delete cascade,

    content    text not null,

    approvals_count    int default 0,
    tasks_count        int default 0,
    memories_referenced uuid[],

    sent_at    timestamptz default now(),
    opened_at  timestamptz,
    clicked_at timestamptz
);

create index idx_briefings_company_id on daily_briefings(company_id);
create index idx_briefings_user_id    on daily_briefings(user_id);
create index idx_briefings_sent_at    on daily_briefings(sent_at);

-- =====================================
-- TASKS — missing fields
-- =====================================

alter table tasks
    add column if not exists thread_id     text,
    add column if not exists priority      text not null default 'normal',
    add column if not exists output        jsonb,
    add column if not exists credits_used  int,
    add column if not exists completed_at  timestamptz;

-- =====================================
-- APPROVALS — missing fields
-- =====================================

alter table approvals
    add column if not exists thread_id   text,
    add column if not exists risk_level  text not null default 'medium',
    add column if not exists feedback    text,
    add column if not exists expires_at  timestamptz default now() + interval '24 hours';
