-- =====================================
-- WHO SENT IT, AS THEY WROTE IT.
--
-- `original_from` is an address, because `first_address()` takes the address out of the
-- From header and drops everything else. What it drops is the sender's own name:
--
--   From: "Yash Madaan (Basecamp)" <notifications@app.basecamp.com>
--          ^^^^^^^^^^^^^^^^^^^^^^  discarded
--
-- That was harmless while mail was only ever read one message at a time. It stops being
-- harmless the moment Alex keeps a card per person, because the card has to be CALLED
-- something - and the only alternatives are worse than useless:
--
--   the address        "rachel-dn1aqt8x4xat@replies.app.basecamp.com asked about pricing"
--   the local part      a routing token invented by a project tool, not a name anybody chose
--
-- A founder asks "what's the story with Rachel". The card has to answer to that word.
--
-- WHY THIS IS A FACT AND NOT A GUESS - the same test Reply-To passed in migration 102. The
-- display name is the sender declaring what to call them, carried in the message they sent.
-- Nothing here parses a signature, splits an address, or infers a human from a token.
--
-- NULL IS COMMON AND MEANS ONE THING: they sent no display name. The card then falls back
-- to the address, which is ugly and true. It never means "we did not look" - the header is
-- read on the way in, with everything else on the row.
-- =====================================

alter table inbound_emails
  add column if not exists from_name text;

comment on column inbound_emails.from_name is
  'The display name on the From header, as the sender wrote it ("Yash Madaan (Basecamp)"). '
  'What a person''s card in the knowledge graph is called, so a founder asking about '
  '"Rachel" reaches the right one. Null means the sender declared no name, not that we '
  'failed to read it.';


-- =====================================
-- WHICH MAIL HAS BEEN READ INTO MEMORY.
--
-- Reading a message into the graph costs an LLM call and writes to shared memory, so it
-- must happen exactly once per message. Without a mark on the row there is no way to ask
-- for "the ones not done yet", and every run would either redo all 444 or redo a window and
-- hope.
--
-- A TIMESTAMP RATHER THAN A BOOLEAN, for the same reason `reply_to` is nullable: it answers
-- "when", which a re-run needs in order to skip cheaply, and it survives the next change to
-- how ingestion works - a column recording WHEN can be compared against a version or a
-- date; a column recording WHETHER can only be thrown away.
-- =====================================

alter table inbound_emails
  add column if not exists memory_ingested_at timestamptz;

create index if not exists idx_inbound_emails_not_ingested
  on inbound_emails (company_id, received_at desc)
  where memory_ingested_at is null;

comment on column inbound_emails.memory_ingested_at is
  'When this message was read into the knowledge graph. Null means not yet - that is the '
  'queue the ingest runs on. Never set unless the ingest actually completed for the row.';

notify pgrst, 'reload schema';
