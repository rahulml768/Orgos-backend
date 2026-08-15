-- =====================================
-- WOULD A REPLY BE THE ANSWER, OR JUST AN EMAIL NOBODY READS.
--
-- Triage answers "what is this" - request, fyi, noise - and the reply step treated `request`
-- as meaning "write back". On a forwarded customer email those are the same thing: somebody
-- wrote to a person and is waiting for that person to write back.
--
-- Reading a mailbox broke that. Measured on the first nine messages this pipeline admitted
-- from the inbox, three of them were requests where writing back is the wrong move:
--
--   a security alert asking you to review an incident on your own repository
--     -> the answer is to go and look. Mail to the alerting service reaches a robot.
--   a calendar invitation asking whether you will attend
--     -> the answer is to RSVP. A sentence saying "yes I'll be there" leaves the invite
--        showing no response, so the organiser still does not know.
--
-- Every one is a real request. Something IS being asked. But the thing being asked for is
-- not a sentence, and answering with one produces an email that either reaches nobody or
-- looks like an answer while leaving the actual ask untouched. That second failure is the
-- expensive one - it is invisible, and the founder believes it was handled.
--
-- SO THIS IS A SEPARATE QUESTION FROM `kind`, AND IT HAS TO BE. Folding it in - a fourth
-- kind, or narrowing what counts as a request - would lose the fact that these DO need the
-- founder. They stay surfaced, they stay in the digest, they still say what is wanted. The
-- only thing that changes is that nobody drafts an email about them.
--
--   reply      a person wrote, and will read what is written back
--   elsewhere  the ask is real and the answer is not an email - act in the tool, RSVP,
--              go and look. Say what is wanted; write nothing.
--
-- NULL MEANS NOT ASKED YET, and the drafting queue requires 'reply' rather than excluding
-- 'elsewhere'. Those differ on exactly the rows that predate this column, and requiring the
-- positive is what stops a migration's worth of untouched rows quietly becoming drafts.
-- =====================================

alter table inbound_emails
  add column if not exists answer_by text;

comment on column inbound_emails.answer_by is
  'reply | elsewhere. Whether writing back is the response being asked for, or whether the '
  'ask is real but lives somewhere email cannot reach it (RSVP, a tool, a dashboard). '
  'Separate from kind on purpose: an "elsewhere" message still needs the founder and still '
  'appears in the digest - it just must not become a drafted email. Null means not asked '
  'yet, and the drafting queue requires ''reply'' rather than excluding ''elsewhere'', so '
  'rows written before this column can never fall through as drafts.';

-- The drafting queue, now that it turns on this too.
create index if not exists inbound_emails_needs_draft_reply
  on inbound_emails (company_id, received_at)
  where draft_status is null and answer_by = 'reply';

notify pgrst, 'reload schema';
