-- =====================================
-- USER INSIGHTS (Alex's personalization + learning log)
-- NOTE: a structured `user_preferences` table already exists (migration 013,
-- one row per user: tone/response_length/likes/dislikes/notes). This is a
-- SEPARATE append-many log so Alex can accumulate facts and lessons over time:
--   • personalization — who the user is + how they like things (kind: profile|preference)
--   • learning loop    — corrections/feedback so mistakes aren't repeated (kind: learning)
-- Injected into Alex's context each turn, like commitments.
-- =====================================

create table if not exists user_insights (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    user_id uuid,                              -- optional per-user scope
    kind text not null default 'preference',   -- profile | preference | learning
    content text not null,
    source text,                               -- explicit | inferred | correction
    active boolean default true,
    created_at timestamptz default now()
);

create index if not exists idx_user_insights_company on user_insights(company_id, active);
