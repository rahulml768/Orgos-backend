-- Migration 005: Add Clerk integration fields to users_profile
-- Run this in Supabase SQL editor

-- 1. Remove FK constraint (users are now managed by Clerk, not Supabase Auth)
ALTER TABLE users_profile DROP CONSTRAINT IF EXISTS users_profile_id_fkey;

-- 2. Add clerk_id for looking up users from Clerk JWT
ALTER TABLE users_profile ADD COLUMN IF NOT EXISTS clerk_id TEXT UNIQUE;

-- 3. Add email field (Clerk provides this, not Supabase Auth anymore)
ALTER TABLE users_profile ADD COLUMN IF NOT EXISTS email TEXT;

-- 4. Index for fast lookup by clerk_id
CREATE INDEX IF NOT EXISTS idx_users_profile_clerk_id ON users_profile(clerk_id);
