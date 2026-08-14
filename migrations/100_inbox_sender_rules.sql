-- =====================================
-- WHAT THIS WORKSPACE HAS ALREADY DECIDED ABOUT A SENDER.
--
-- Measured on a real business mailbox: of the 87 messages a week that survive the free
-- structural tier, 81 come from TWO addresses - a project tool and Basecamp. Judging those
-- 81 individually, every week, forever, is the expensive way to reach an answer somebody
-- already gave the first time.
--
-- So a decision about a sender is worth keeping. That is all this table is: not a model, not
-- a score, just "we settled this one, here is when and why".
--
-- WHY A SENDER AND NOT A PATTERN. A rule you can read is a rule you can argue with: "I
-- stopped surfacing info@canvasclient.com after 54 of them" can be shown to a founder,
-- checked, and undone. "Emails like this are noise" drifts, cannot be explained, and cannot
-- be pointed at when it turns out to be wrong.
--
-- WHAT MAY NEVER BE LEARNED: `drop`. The verdicts here are hold and surface, and the
-- constraint enforces it rather than a comment asking nicely.
--
--   A wrong `surface` costs one notification. It is visible, and it is annoying at worst.
--   A wrong `hold` still leaves the message readable, so the mistake can be found.
--   A wrong `drop` is invisible AND self-confirming: once something stops being shown, it
--   can never be discovered to have mattered, so the error can never be proven wrong and
--   never gets fixed. A system that can learn its way to drop does not slowly improve; it
--   slowly goes blind while reporting success.
--
-- Dropping stays where the evidence is structural and the sender supplied it - a
-- List-Unsubscribe header is a mass sender saying so itself. That is not a judgement about
-- whether the founder cares, which is the only kind of judgement made here.
--
-- WHO TAUGHT IT MATTERS, so `created_by` is not decoration. A founder saying "stop showing
-- me this" outranks the structural tier - if they want the Render alerts, they get them,
-- headers or no headers. A rule the model proposed does not: it applies after structural,
-- and it is the one that has to be checked against what the founder actually does.
-- =====================================

create table if not exists inbox_sender_rules (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,

    -- The address, lowercased. Not a domain: nucleoanalytics.com is this founder's own
    -- company, and a domain rule there would hide their colleagues along with the tooling.
    sender text not null,

    verdict text not null check (verdict in ('hold', 'surface')),

    -- In words, and shown to the founder. A rule whose reason cannot be read is one nobody
    -- can tell is wrong.
    reason text,

    -- What it was decided on. "After 54 of them" is the difference between a rule and a
    -- guess, and it is what makes an explanation convincing.
    evidence_count int not null default 1,

    -- founder | model. Founder rules outrank the structural tier; model rules do not.
    created_by text not null default 'model',

    -- Withdrawn rather than deleted, so "why did this stop being held?" stays answerable.
    active boolean not null default true,

    created_at      timestamptz not null default now(),
    last_applied_at timestamptz
);

create unique index if not exists inbox_sender_rules_unique
  on inbox_sender_rules (company_id, sender);

create index if not exists inbox_sender_rules_active
  on inbox_sender_rules (company_id, active);

comment on table inbox_sender_rules is
  'One settled decision per sender per workspace. hold | surface only - nothing may learn '
  'its way to drop, because a wrong drop is invisible and therefore unfalsifiable.';
comment on column inbox_sender_rules.created_by is
  'founder rules outrank the structural tier (they asked for it explicitly); model rules '
  'apply only after it, and are the ones that must be checked against founder behaviour.';

notify pgrst, 'reload schema';
