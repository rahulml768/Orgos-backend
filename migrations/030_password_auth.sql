-- Simple email/password auth (replaces Clerk for new signups).
-- Existing users with clerk_id only can re-register or reset via admin.

ALTER TABLE users_profile
  ADD COLUMN IF NOT EXISTS password_hash TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS idx_users_profile_email_lower
  ON users_profile (LOWER(email))
  WHERE email IS NOT NULL AND email <> '';
