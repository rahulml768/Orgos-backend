-- =====================================
-- BRIEFING SUBJECT — lets a briefing say what it is ABOUT, so an incident alert
-- can stop being shown once its subject is gone.
--
-- Campaign guardrail alerts are written into daily_briefings, and get_latest()
-- always returns the newest row. So an alert about a campaign that was later
-- deleted kept sitting on the dashboard as "today's briefing" forever, telling the
-- founder money was burning on something that no longer exists.
-- =====================================

alter table daily_briefings
    add column if not exists kind text not null default 'daily',   -- daily | campaign_alert
    add column if not exists subject_id uuid;                      -- what it's about, when it's about one thing

create index if not exists idx_briefings_company_kind
    on daily_briefings(company_id, kind);

notify pgrst, 'reload schema';
