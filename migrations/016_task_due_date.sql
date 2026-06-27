-- =====================================
-- TASK DUE DATES
-- Adds an optional deadline to tasks. "overdue" is NOT a stored status — it is
-- derived (due_date < today AND status is pending/in_progress) so it updates
-- automatically with time without needing a background job.
-- Stored statuses stay: pending | in_progress | done | cancelled
-- (UI/Alex present 'done' as "Completed" and surface "Overdue" when due_date passed)
-- =====================================

alter table tasks add column due_date date;

create index idx_tasks_due_date on tasks(due_date);
