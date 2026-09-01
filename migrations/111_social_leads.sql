-- =====================================
-- SOCIAL → LEAD. The join between a comment and a person sales can work.
--
-- The classifier already tags comments `buying_interest` and has since migration 089;
-- nothing has ever read that tag. This adds the two columns needed to turn the tag into
-- a lead, and nothing more.
--
-- WHY A SECOND IDENTITY. leads.capture() de-duplicates on email, which is the right key
-- for a form and the wrong one here: a comment carries a name and a platform handle, and
-- usually no email at all. Without a second key the same commenter becomes a new lead on
-- every post they touch, and every ratio computed from the pipeline (cost per lead, cost
-- per meeting) quietly inflates. `social_ref` is that key - "linkedin:<author>" - unique
-- per company, and only where it is set, so the millions of form leads with no social
-- identity are unaffected.
--
-- WHY THE LINK GOES BOTH WAYS. social_interactions.lead_id answers "did this comment ever
-- become anything", which is what makes the loop reportable; leads.social_ref answers
-- "who is this person on the platform", which is what stops duplicates. Neither replaces
-- the other.
-- =====================================

alter table leads
    add column if not exists social_ref text;

-- Partial + unique: one lead per social identity per company, while leaving every lead
-- without a social identity out of the constraint entirely.
create unique index if not exists idx_leads_company_social_ref
    on leads(company_id, social_ref)
    where social_ref is not null;

comment on column leads.social_ref is
    'Stable per-platform identity for a lead that came from social, as "<platform>:<author>". '
    'The de-duplication key when there is no email. Never guessed - only set when the '
    'platform gave us an author id.';


alter table social_interactions
    add column if not exists lead_id uuid references leads(id) on delete set null;

create index if not exists idx_social_interactions_lead
    on social_interactions(company_id, lead_id)
    where lead_id is not null;

comment on column social_interactions.lead_id is
    'The lead this comment or DM produced, once contact details actually arrived. Null is '
    'the normal state: interest without a way to reach the person is a signal, not a lead.';

notify pgrst, 'reload schema';
