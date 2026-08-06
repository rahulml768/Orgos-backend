-- =====================================
-- OPEN QUESTIONS - the things Alex asked and never got an answer to.
--
-- Alex could already ask a question unprompted (the meeting follow-up: "what came out of
-- that call?"). What he could not do is REMEMBER having asked. The question went out to
-- Slack, email and the dashboard, and then existed nowhere - so a founder who saw it on
-- their phone and meant to reply later was never asked again, and Alex would happily open
-- the next conversation as though he had never wondered.
--
-- A commitment is something WE owe. This is the mirror: something we are waiting on FROM
-- the founder. Same discipline, opposite direction, so it gets its own table rather than a
-- flag on commitments.
--
-- `channel_ref` is where the question was asked, keyed by platform, in that platform's own
-- ids. That is what lets a reply be matched back to the question it answers, instead of
-- arriving as a sentence about nothing:
--
--   {"slack":    {"channel_id": "C123",          "thread_id": "1700.2"},
--    "whatsapp": {"channel_id": "919876543210",  "thread_id": "wamid.HBg..."}}
--
-- One question, several places it can be answered - the same nudge goes to a Slack thread
-- and to a phone, and either reply must close the same row. Keyed by platform so the
-- lookup stays one containment match rather than a column per platform.
-- =====================================

create table if not exists open_questions (
    id            uuid primary key default gen_random_uuid(),
    company_id    uuid not null references companies(id) on delete cascade,

    -- What it is about. subject_id is deliberately untyped by FK: the subject today is a
    -- meeting (marketing_calendar_items), and the next one will not be.
    subject_kind  text not null default 'meeting',
    subject_id    uuid,
    subject_label text,

    question      text not null,

    -- Where we asked, so an answer given there can be routed back to this row.
    channel_ref   jsonb,

    asked_at      timestamptz not null default now(),
    answered_at   timestamptz,
    answer        text
);

-- One open question per thing. Asking about the same meeting on every heartbeat tick is
-- exactly the nagging this feature has to not become; the partial predicate lets a question
-- with no subject (a general one) still be recorded more than once.
create unique index if not exists uq_open_questions_subject
    on open_questions(company_id, subject_kind, subject_id)
    where subject_id is not null;

-- The read on every turn: "what am I still waiting on from this founder".
create index if not exists idx_open_questions_unanswered
    on open_questions(company_id, asked_at desc)
    where answered_at is null;

-- The Slack thread lookup: a reply arrives, which question is it answering?
create index if not exists idx_open_questions_channel_ref
    on open_questions using gin (channel_ref);

notify pgrst, 'reload schema';
