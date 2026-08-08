-- =====================================
-- EXTERNAL REF - the chat platform conversation a session mirrors.
--
-- A founder who briefs Alex from WhatsApp gets the work done and then finds nothing in the
-- app: the turns live in an in-process cache that a deploy wipes. So the SEO audit ordered
-- from a phone at midnight exists only as a WhatsApp bubble, and opening the product shows
-- a company that apparently did nothing. One Alex across surfaces is the promise; a
-- conversation that only exists on one of them is not that.
--
-- Nullable and unconstrained by design: sessions started in the app have no external
-- conversation, and that is the normal case, not a missing value.
--
-- The unique index is what makes this a MIRROR rather than a pile. Without it, two
-- messages arriving together each create a session and the conversation splits in half -
-- and once split, nothing can put it back together, because there is no longer one answer
-- to "which session is this conversation".
-- =====================================

alter table chat_sessions
    add column if not exists external_ref text;

comment on column chat_sessions.external_ref is
    'The chat-platform conversation this session mirrors, as "<platform>:<conversation>" '
    '(e.g. "whatsapp:917307835248"). Null for sessions started in the app.';

create unique index if not exists chat_sessions_external_ref_uniq
    on chat_sessions (company_id, external_ref)
    where external_ref is not null;

notify pgrst, 'reload schema';
