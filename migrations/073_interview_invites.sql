-- Letting the candidate pick the time.
--
-- Scheduling was the one step that could not be taken without leaving the product: a slot
-- could be written onto the calendar, but only after somebody had already agreed a time
-- with the candidate somewhere else. So the actual work - proposing times, waiting, being
-- told none of them work, proposing again - happened in an inbox nobody could see, and the
-- pipeline showed a stage that had silently stalled.
--
-- The careers page solved the same shape of problem: something a stranger with no account
-- must be able to use. This borrows it, with a token rather than a readable slug, because
-- a job listing is meant to be found and an interview invitation is meant for one person.

create table if not exists interview_invites (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    candidate_id uuid not null references candidates(id) on delete cascade,
    requisition_id uuid references requisitions(id) on delete set null,

    -- The whole address. Unguessable because anyone holding it can book a real meeting
    -- with a real person, and there is no login behind it to catch a wrong one.
    token text not null unique,

    -- The times offered, as ISO strings. A list rather than rows because they are offered
    -- and expire together, and one of them being chosen ends all of them - there is no
    -- state a single option carries on its own.
    options jsonb not null default '[]'::jsonb,
    duration_minutes int not null default 45,
    note text,

    chosen_slot timestamptz,
    chosen_at timestamptz,
    -- The calendar item the choice created, so a reschedule can find and move it rather
    -- than leaving a second meeting behind.
    calendar_item_id uuid,

    -- An invitation with no end date is one that gets accepted in March for a role filled
    -- in January. Enforced when it is opened, not by a cleanup job.
    expires_at timestamptz,

    created_by text,
    created_at timestamptz default now()
);

create index if not exists idx_interview_invites_candidate
    on interview_invites(candidate_id, created_at desc);
create index if not exists idx_interview_invites_company
    on interview_invites(company_id, chosen_at);

-- Only one invitation can be live for a candidate at a time. Two open invitations means
-- two links in their inbox, and whichever they click is a coin toss the company then has
-- to honour.
create unique index if not exists idx_interview_invites_one_open
    on interview_invites(candidate_id) where chosen_at is null;

notify pgrst, 'reload schema';
