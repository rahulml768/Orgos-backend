-- =====================================
-- FOLLOWING A PROMISE THROUGH: send it, remind about it, and let the right specialist
-- make it.
--
-- 121 found the promises and prepared something for each. Three things were still missing
-- between "prepared" and "kept":
--
--   the send       a prepared reply sat in a document and the founder copied it into
--                  Gmail by hand. `email_draft` holds the message itself, and
--                  `approval_id` links the one approval that sends it. There is one
--                  approval per job, so a retried delivery never asks twice.
--   the nudge      nothing said "this is due tomorrow". `reminded_for` records the due
--                  date a reminder was sent for, so each due date is reminded once and
--                  a moved deadline is reminded again.
--   the maker      a promised deck was drafted by Alex as prose. `prepared_by` records
--                  which specialist actually made it, so the founder knows who to ask.
-- =====================================

alter table proactive_work
  add column if not exists email_draft jsonb,
  add column if not exists approval_id uuid,
  add column if not exists prepared_by text;

alter table commitments
  add column if not exists reminded_for date;

notify pgrst, 'reload schema';
