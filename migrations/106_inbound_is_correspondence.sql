-- =====================================
-- DID A PERSON WRITE THIS, OR DID SOFTWARE SEND IT.
--
-- The ingest already decides this for every message it reads - it is what stops the
-- knowledge graph filling up with Indeed, Uber Receipts and Rolls-Royce - and then throws
-- the answer away. Everything downstream that needs it has been guessing again from
-- whatever it had to hand, and guessing differently.
--
-- The cost of not having it, measured: "who is waiting on a reply" used the existence of a
-- contact card as a stand-in. A card is opened the first time a sender's message reads as
-- correspondence, and from then on EVERY message from that address inherits the verdict - so
-- one borderline call promoted a project tool's "Milestone Added: R&D" and a login OTP into
-- things a client was waiting on. The judgement was right per message and useless per sender,
-- because it was never written down next to the message it was about.
--
-- NULL MEANS NOT YET JUDGED, which is different from false. Mail that arrived before this
-- column, or that the ingest has not reached, is unknown rather than machine-sent - and a
-- caller filtering for correspondence must require `is true` rather than `is not false`, so
-- an unread backlog stays silent instead of arriving as a pile of false alarms.
-- =====================================

alter table inbound_emails
  add column if not exists is_correspondence boolean;

create index if not exists idx_inbound_emails_correspondence
  on inbound_emails (company_id, received_at desc)
  where is_correspondence is true;

comment on column inbound_emails.is_correspondence is
  'True when a human composed this message to a particular recipient - a client, colleague, '
  'supplier or candidate - however it was delivered. False when software produced it from a '
  'template and an event (receipt, alert, newsletter, task notification), however specifically '
  'it is about us. Null means not yet judged, which is not the same as false.';

notify pgrst, 'reload schema';
