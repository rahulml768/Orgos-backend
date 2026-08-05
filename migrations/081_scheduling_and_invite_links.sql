-- Two gaps that both end at the same place: a candidate holding a link that goes nowhere.
--
-- 1. THE INVITATION KEEPS ITS JOINING ADDRESS
--
-- An invite recorded which slot was chosen and which calendar row it made, but not the
-- address of the meeting itself. So a candidate who booked on Monday and opened the same
-- link on Thursday to find the joining details was shown a confirmation with nothing to
-- join, and the link they needed existed only in an email they may never have received.
--
-- 2. WHEN THIS COMPANY IS AVAILABLE
--
-- Proposing interview times means choosing a working day, an hour and a time zone. None of
-- those are facts about the world - they are facts about THIS company, and a product that
-- guesses them sends a candidate in Manila three options at 3am and teaches them exactly
-- how much attention was paid. So the times are not inferred, they are recorded once and
-- used from then on; where a company has not recorded them, scheduling stays a task for a
-- person rather than a guess wearing a calendar invite.

ALTER TABLE interview_invites
    ADD COLUMN IF NOT EXISTS join_url text,
    ADD COLUMN IF NOT EXISTS calendar_link text,
    ADD COLUMN IF NOT EXISTS external_event_id text;

CREATE TABLE IF NOT EXISTS hiring_scheduling (
    company_id uuid PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,

    -- IANA zone ("Asia/Kolkata"), not an abbreviation. "IST" is India, Ireland and Israel
    -- depending on who typed it, and an offset alone is wrong twice a year in half the
    -- world. NULL means nobody has said - which is a valid answer, and the reason the
    -- automatic path steps aside rather than picking one.
    timezone text,

    -- 0 = Monday … 6 = Sunday. A working week is not the same everywhere, and a company
    -- that works Sunday to Thursday must not be offered Saturday slots.
    work_days smallint[] NOT NULL DEFAULT '{0,1,2,3,4}',
    work_start time NOT NULL DEFAULT '10:00',
    work_end   time NOT NULL DEFAULT '18:00',

    -- The granularity offered, how soon is too soon, and how far ahead to look. Lead time
    -- is the one people forget: an invitation that offers a slot in forty minutes is one
    -- nobody can accept.
    slot_minutes smallint NOT NULL DEFAULT 30,
    lead_time_hours smallint NOT NULL DEFAULT 24,
    horizon_days smallint NOT NULL DEFAULT 10,

    -- How many options a candidate is shown. Three is a choice; twelve is a survey.
    options_offered smallint NOT NULL DEFAULT 4,

    updated_by text,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

COMMENT ON TABLE hiring_scheduling IS
    'When this company is available to interview. Recorded from the owner, never inferred '
    '- without it, offering times stays a task for a person.';
