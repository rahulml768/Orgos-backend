-- =====================================
-- THE THIRD DOOR: WHAT WE SENT.
--
-- Everything read so far arrived: forwarded by the founder, or found in their inbox. Both
-- answer "who wrote to us". Neither answers the question a relationship graph is actually
-- for - WHO DO WE KNOW - because the strongest evidence of knowing someone is that we
-- wrote to THEM, and nothing in this system has ever looked at that.
--
-- Measured before this migration: 96 person cards, 21 with an address, and of those 21 most
-- were our own staff, a no-reply, or a notification relay. Genuinely external humans: three.
-- A founder who has emailed four hundred people had four hundred warm paths on file
-- somewhere Gmail could hand over, and the graph knew about three of them.
--
-- WHY A FLAG AND NOT JUST A WIDER QUERY. The OAuth scope already permits it, which is
-- exactly why the decision cannot be left to the scope: "we may" is not "they agreed".
-- Reading a sent folder is a broader thing than reading an inbox - it is the founder's own
-- words, to everyone they have ever written to, including the mail they would never have
-- forwarded. Turning that on for every mailbox already connected, because one workspace
-- asked for it, is the silent-widening this file exists to prevent. So it defaults to
-- FALSE, and a workspace that wants it says so.
--
-- WHAT SENT MAIL IS ALLOWED TO DO, once on: create and reinforce the person card for the
-- RECIPIENT, and nothing else. It is deliberately outside `_ADMISSIBLE`, so no sweep will
-- triage it, extract from it, or draft a reply to it - a system answering its own outbound
-- mail is the failure mode here, and the allowlist already prevents it as long as the
-- source stays 'sent'.
-- =====================================

alter table gmail_sync_state
  add column if not exists sent_enabled boolean not null default false;

comment on column gmail_sync_state.sent_enabled is
  'Read this mailbox''s SENT folder too, for the relationship graph only. Off by default: '
  'the OAuth scope permits it, the workspace still has to ask for it.';

notify pgrst, 'reload schema';
