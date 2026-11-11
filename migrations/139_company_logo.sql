-- A company's own logo, shown in the sidebar in place of Agentra's (white-label).
-- Stored as a small data URL, the same way profile photos are (see 113). Run once in the
-- Supabase SQL editor. Safe to run again.
alter table companies add column if not exists logo_url text;
