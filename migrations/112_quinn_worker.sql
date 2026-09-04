-- ─────────────────────────────────────────────────────────────────────────────
-- 112  Quinn Autonomous Worker — state + schedule tables
-- ─────────────────────────────────────────────────────────────────────────────

-- 1. Per-company post schedule (when Quinn should auto-post each day)
create table if not exists quinn_post_schedule (
    id              uuid primary key default gen_random_uuid(),
    company_id      uuid not null references companies(id) on delete cascade,
    platform        text not null,          -- 'twitter', 'linkedin', etc.
    slot_hour_utc   int  not null,          -- 0-23 UTC hour
    slot_minute_utc int  not null default 0,
    is_active       bool not null default true,
    draft_mode      bool not null default true,   -- true = save draft, false = auto-post
    created_at      timestamptz default now(),
    unique(company_id, platform, slot_hour_utc, slot_minute_utc)
);

comment on table quinn_post_schedule is
    'When Quinn should autonomously generate + post on each platform per day. '
    'draft_mode=true means Quinn saves a draft for founder approval; false = auto-post.';

-- 2. Competitor / keyword monitoring targets
create table if not exists quinn_monitor_targets (
    id              uuid primary key default gen_random_uuid(),
    company_id      uuid not null references companies(id) on delete cascade,
    platform        text not null default 'twitter',
    handle          text,                   -- @competitor handle to watch
    keyword         text,                   -- keyword/phrase to watch (alternative to handle)
    monitor_type    text not null default 'competitor',  -- 'competitor' | 'keyword' | 'mention'
    last_seen_id    text,                   -- last tweet/post id processed
    x_user_id      text,                   -- resolved numeric user_id (cached)
    is_active       bool not null default true,
    created_at      timestamptz default now()
);

comment on table quinn_monitor_targets is
    'Accounts and keywords Quinn watches autonomously. When a new post matches, '
    'Quinn generates a smart reply (draft or auto-post based on company settings).';

-- 3. Quinn autonomous action log (what Quinn did, when, result)
create table if not exists quinn_worker_log (
    id              uuid primary key default gen_random_uuid(),
    company_id      uuid not null references companies(id) on delete cascade,
    action_type     text not null,          -- 'scheduled_post' | 'monitor_reply' | 'engagement'
    platform        text not null,
    trigger         text,                   -- 'schedule' | 'monitor' | 'engagement_loop'
    generated_text  text,
    post_id         text,                   -- platform post id if posted
    status          text not null default 'draft',  -- 'draft' | 'posted' | 'failed'
    error_msg       text,
    monitor_target_id uuid references quinn_monitor_targets(id),
    created_at      timestamptz default now()
);

comment on table quinn_worker_log is
    'Audit trail of every autonomous action Quinn takes — scheduled posts, '
    'monitor replies, engagement — with status and any errors.';

-- 4. Worker heartbeat (know if the worker is alive)
create table if not exists quinn_worker_heartbeat (
    company_id      uuid primary key references companies(id) on delete cascade,
    last_seen_at    timestamptz default now(),
    worker_version  text,
    error_msg       text
);

-- Indexes
create index if not exists idx_quinn_schedule_company
    on quinn_post_schedule(company_id) where is_active = true;

create index if not exists idx_quinn_monitor_company
    on quinn_monitor_targets(company_id) where is_active = true;

create index if not exists idx_quinn_log_company_time
    on quinn_worker_log(company_id, created_at desc);

notify pgrst, 'reload schema';
