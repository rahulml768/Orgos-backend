-- What each weekly scan found besides the score: competitors' rates, what to do, sites the engines read.
alter table ai_visibility_scans add column if not exists insights jsonb not null default '{}'::jsonb;
notify pgrst, 'reload schema';
