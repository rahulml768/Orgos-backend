-- Migration 009: Remove auth.users FK constraints (users managed by Clerk, not Supabase Auth)
-- Run in Supabase SQL editor AFTER migrations 001-008

-- companies.owner_id
ALTER TABLE companies DROP CONSTRAINT IF EXISTS companies_owner_id_fkey;
ALTER TABLE companies ADD CONSTRAINT companies_owner_id_fkey
    FOREIGN KEY (owner_id) REFERENCES users_profile(id) ON DELETE SET NULL;

-- company_members.user_id
ALTER TABLE company_members DROP CONSTRAINT IF EXISTS company_members_user_id_fkey;
ALTER TABLE company_members ADD CONSTRAINT company_members_user_id_fkey
    FOREIGN KEY (user_id) REFERENCES users_profile(id) ON DELETE CASCADE;

-- company_members.invited_by (just drop - nullable, no FK needed)
ALTER TABLE company_members DROP CONSTRAINT IF EXISTS company_members_invited_by_fkey;

-- user_sessions.user_id
ALTER TABLE user_sessions DROP CONSTRAINT IF EXISTS user_sessions_user_id_fkey;
ALTER TABLE user_sessions ADD CONSTRAINT user_sessions_user_id_fkey
    FOREIGN KEY (user_id) REFERENCES users_profile(id) ON DELETE CASCADE;

-- invitations.invited_by (just drop)
ALTER TABLE invitations DROP CONSTRAINT IF EXISTS invitations_invited_by_fkey;

-- approvals.reviewed_by (just drop - nullable reviewer)
ALTER TABLE approvals DROP CONSTRAINT IF EXISTS approvals_reviewed_by_fkey;
