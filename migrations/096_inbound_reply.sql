-- =====================================
-- THE REPLY ITSELF.
--
-- Steps 1-5 end with an email that is understood: whose it is, what it asks, and which
-- address the answer must leave from. Nothing has been written, and nothing has gone out.
-- This is the last step, and the only one a customer ever sees.
--
-- THE DRAFT AND THE SEND ARE TWO DIFFERENT EVENTS, and that separation is the whole
-- design. Writing costs a model call and is reversible - a bad draft is deleted and nobody
-- knows. Sending is not: an email to a customer cannot be recalled, and one wrong reply
-- from a founder's own address costs more trust than every correct one earns. So the draft
-- is written here and STOPS, and the founder's approval is what turns it into a send.
--
-- WHY THE DRAFT IS STORED ON THE EMAIL AND NOT ONLY ON THE APPROVAL. The approval is the
-- decision; this row is the record. An approval can be rejected, expire, or be reviewed by
-- someone who then rewrites the text - and afterwards the question "what did we say to this
-- customer, and when" still has to have an answer. Keeping the draft here means the thread
-- reads as a thread rather than as a decision log.
--
-- draft_status IS THE ONLY THING THAT STOPS A SECOND DRAFT. Two sweeps and the webhook's
-- own immediate pass can all reach the same row, and each would happily pay for its own
-- model call and raise its own approval - which the founder sees as the same customer email
-- asking to be answered three times. Written before the approval is raised, so the row is
-- claimed even if raising it fails.
--
--   drafted   written, waiting on a person. Nothing has been sent.
--   sent      it went. sent_at says when.
--   failed    the send was approved and did not go - send_error says why. NOT 'sent'.
--   rejected  the founder said no. Not re-drafted; they did not want this answered.
--   skipped   nothing to draft (an fyi, a bounce, or an address still unresolved).
--
-- THERE IS NO 'approved' VALUE ON PURPOSE. Approval is not a state this row rests in - the
-- send runs inside the approval, so the row moves from drafted straight to sent or failed.
-- A row sitting in 'approved' would mean an approval that executed nothing, which is
-- exactly the failure that must not be able to look like success.
-- =====================================

alter table inbound_emails
  add column if not exists draft_subject text,
  add column if not exists draft_body    text,
  add column if not exists draft_status  text,
  add column if not exists draft_error   text,
  -- What the draft could NOT answer from what we actually know. Shown to the founder with
  -- the draft, because a confident reply built on a fact nobody has is the one mistake
  -- this feature can make that the customer sees.
  add column if not exists draft_unknowns text,
  add column if not exists approval_id   uuid,
  add column if not exists sent_at       timestamptz,
  add column if not exists send_error    text;

comment on column inbound_emails.draft_status is
  'drafted | sent | failed | rejected | skipped. Null means not looked at yet. This is '
  'what stops a second draft: the webhook''s immediate pass and the sweep can both reach '
  'the same row, and each would raise its own approval for the same customer email.';
comment on column inbound_emails.draft_body is
  'The reply as written, before any edit the founder makes at approval time. What was '
  'actually sent is the approval''s payload - this is what Alex proposed.';
comment on column inbound_emails.draft_unknowns is
  'Anything the sender asked that could not be answered from this company''s recorded '
  'facts. Empty when the draft answered everything. Never guessed over: a price invented '
  'for a customer is worse than a draft that says the price was not on file.';
comment on column inbound_emails.send_error is
  'Why an approved reply did not go out. A send that fails leaves draft_status = failed, '
  'never sent - a customer email recorded as answered when nothing left is the one lie '
  'nobody would ever catch.';

-- What the drafting sweep looks for: understood, needs answering, address settled, and
-- nothing written yet. Partial, because that is a handful of rows out of everything that
-- ever arrived.
create index if not exists inbound_emails_needs_draft
  on inbound_emails (company_id, received_at)
  where draft_status is null;

notify pgrst, 'reload schema';
