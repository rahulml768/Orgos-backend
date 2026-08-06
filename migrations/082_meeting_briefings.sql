-- =====================================
-- MEETING BRIEFINGS - two more things Alex writes without being asked.
--
-- daily_briefings.kind was introduced (058) with two values in its comment, 'daily' and
-- 'campaign_alert'. It now carries two more: the brief Alex writes before a meeting and
-- the nudge he sends after one. No constraint changes - the column is free text with a
-- default - but the enumeration in the schema was the only place that said what the
-- values are, and a stale list there is how the next person writes a query that silently
-- misses half the rows.
--
-- The index from 058 (company_id, kind) is what keeps the "has the MORNING briefing gone
-- out today" check cheap now that it has to filter by kind rather than count every row.
-- =====================================

comment on column daily_briefings.kind is
    'What Alex wrote: daily | campaign_alert | meeting_prep | meeting_followup';

comment on column daily_briefings.subject_id is
    'The thing it is about, when it is about one thing - a campaign id for campaign_alert, '
    'a marketing_calendar_items id for meeting_prep and meeting_followup.';

notify pgrst, 'reload schema';
