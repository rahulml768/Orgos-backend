-- =====================================
-- RELABEL THE STALE-APPROVAL NAG - so the morning briefing can happen again.
--
-- daily_briefings is the one table everything Alex writes unprompted lands in, and `kind`
-- is the only thing telling those apart. The stale-approval alert in MonitoringService was
-- written with no kind at all, so it took the column default ('daily') and became
-- indistinguishable from a real morning check-in.
--
-- BriefingService.exists_today() asks "is there a kind='daily' row today?" before writing
-- the briefing. The nag answered yes. And because an approval stays stale until a person
-- answers it, the nag was rewritten on every 30-minute heartbeat tick - so the answer was
-- yes from the first tick of every day onwards, and the founder's briefing was skipped
-- every day, silently, for as long as one approval sat unanswered.
--
-- The code fix (kind="stale_approval" + a per-day marker) stops new rows. It cannot undo
-- the ones already written: those still read as kind='daily', so exists_today() would keep
-- returning true for the current UTC day and the briefing would stay blocked until
-- midnight. Hence this backfill.
--
-- Matched on content because that is the only trace these rows left - they carry no
-- subject_id and no other marker. The string is the exact literal from
-- MonitoringService._alert_stale_approvals, which has never changed.
-- =====================================

update daily_briefings
   set kind = 'stale_approval'
 where kind = 'daily'
   and content like '%approval(s) waiting over%';

-- exists_today() and get_latest() both filter on kind for a single company, and the
-- existing (company_id, kind) index from 058 already serves that.

notify pgrst, 'reload schema';
