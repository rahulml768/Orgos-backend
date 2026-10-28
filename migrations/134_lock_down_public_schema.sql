-- Answers Supabase's two notices (security advisor, and "new tables need grants from Oct 30").
-- Run once in the Supabase SQL editor. Safe to run again.
--
-- WHY THIS IS SAFE: the backend talks to Supabase with the service_role key, and service_role
-- bypasses row-level security. The frontend does not call Supabase directly at all (it goes
-- through the backend), so nothing in the product uses the anon or authenticated roles.
--
-- 1. Row-level security ON for every table in public. With no policies, anon/authenticated
--    can read and write nothing - which is what "rls_disabled_in_public" and
--    "sensitive_columns_exposed" are warning about: today anyone holding the project URL and the
--    public anon key could read, edit and delete these tables.
do $$
declare t record;
begin
  for t in select tablename from pg_tables where schemaname = 'public' loop
    execute format('alter table public.%I enable row level security', t.tablename);
  end loop;
end $$;

-- 2. Take the API roles' table privileges away as well, so a table that later loses RLS by
--    mistake is still closed.
revoke all on all tables in schema public from anon, authenticated;
revoke all on all sequences in schema public from anon, authenticated;

-- 3. Existing tables keep their service_role access. From 30 Oct 2026 Supabase no longer grants
--    it automatically to NEW tables, so every migration that creates a table must end with:
--
--      grant select, insert, update, delete on public.<table> to service_role;
--      alter table public.<table> enable row level security;
--
--    Without the grant the backend gets "permission denied" on that table.
grant usage on schema public to service_role;
grant select, insert, update, delete on all tables in schema public to service_role;
grant usage, select on all sequences in schema public to service_role;
