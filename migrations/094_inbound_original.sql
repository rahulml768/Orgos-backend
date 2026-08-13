-- =====================================
-- WHO ACTUALLY WROTE THIS, AND WHICH MAILBOX IT CAME TO.
--
-- A forwarded email arrives from the founder. The person who needs answering is inside it,
-- and so is the address they wrote to - both as plain text in the body, because forwarding
-- flattens the original into prose.
--
-- original_to IS THE ONE THAT MATTERS, and not for the reason it looks like. It decides
-- which address the reply goes FROM. A customer wrote to info@; a reply from rahul@ leaves
-- their thread and reads as a stranger answering a conversation they were not part of. So
-- this column is what the send-as step reads, and a WRONG value here is worse than no
-- value: no value asks the founder, a wrong one sends.
--
-- extracted_from RECORDS HOW WE KNOW, because the three ways are not equally trustworthy:
--
--   attachment  the founder forwarded the original as a file. Structured, exact.
--   body        parsed out of the forwarded block. Gmail, Outlook and Apple Mail each
--               write that block differently, and mobile clients differently again.
--   none        no forwarded block was found. For a directly-written email that is the
--               correct answer, not a failure - there is no original to find.
--
-- There is deliberately no 'model' value yet. Extraction is a lookup, not a judgement, and
-- a model asked for headers always returns some - a confidently wrong original_to is a
-- reply sent from the wrong mailbox, discovered after it has gone.
-- =====================================

alter table inbound_emails
  add column if not exists original_subject    text,
  add column if not exists original_date       text,
  add column if not exists original_message_id text,
  add column if not exists extracted_from      text;

comment on column inbound_emails.original_to is
  'The mailbox the customer actually wrote to. Decides which address the reply is sent '
  'FROM. Null means we could not tell - which is a question for the founder, never a '
  'default to whichever account happens to be connected.';
comment on column inbound_emails.original_date is
  'The date line as written in the forwarded block, not a parsed timestamp. Every mail '
  'client formats it differently and half carry no timezone; a timestamp parsed out of '
  'that would be wrong in a way that reads as precise.';
comment on column inbound_emails.extracted_from is
  'attachment | body | none. How original_* was obtained, so a later step can weigh it. '
  'Null means extraction has not run yet.';

-- The extractor's queue: triaged, worth acting on, not yet looked at. fyi and noise are
-- excluded because neither is going to be replied to, and reading them costs the same.
create index if not exists inbound_emails_needs_extract
  on inbound_emails (company_id, received_at)
  where extracted_from is null;

notify pgrst, 'reload schema';
