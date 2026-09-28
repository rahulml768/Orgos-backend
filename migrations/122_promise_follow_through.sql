

alter table proactive_work
  add column if not exists email_draft jsonb,
  add column if not exists approval_id uuid,
  add column if not exists prepared_by text;

alter table commitments
  add column if not exists reminded_for date;

notify pgrst, 'reload schema';
