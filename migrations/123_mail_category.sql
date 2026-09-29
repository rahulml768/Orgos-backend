-- What each received message IS, decided once and read by everything that acts on mail:
-- the waiting-on-a-reply list, the reply-address question, the reply drafter and proactive
-- work. Before this, each asked its own question, and newsletters, job alerts and
-- fundraising appeals passed whichever one was looser.
alter table inbound_emails
  add column if not exists mail_category text,
  add column if not exists mail_category_why text,
  add column if not exists mail_classified_at timestamptz;

create index if not exists inbound_emails_unclassified
  on inbound_emails(company_id, received_at desc)
  where source = 'inbox' and mail_classified_at is null;

notify pgrst, 'reload schema';
