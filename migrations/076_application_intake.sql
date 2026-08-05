-- One application per person per role, enforced by the database.
--
-- `apply_to_job` checks for an existing application before inserting one. That check is
-- correct and it is not enough: between the SELECT and the INSERT there is a window, and
-- a careers page is exactly where two requests arrive inside it - a double-click, an
-- impatient refresh, a form retried by a flaky mobile connection. The result is two cards
-- for one person, two auto-screens, and two rejection emails.
--
-- This is the one part of the intake flow that CAN be made atomic, so it is. Everything
-- after the candidate row (storage, the parse, demographics) spans systems that share no
-- transaction, and is handled as resumable steps in app/services/hiring/intake.py.
--
-- The index is partial and expression-based because the applicant's email lives in the
-- profile jsonb rather than a column:
--   * lower(...) so Alex@Example.com and alex@example.com are one person, matching the
--     normalisation the service already does before it compares.
--   * WHERE ... IS NOT NULL so agent-sourced candidates, which carry no email, are not
--     all treated as the same person and collapsed into one row per requisition.

CREATE UNIQUE INDEX IF NOT EXISTS uq_candidates_requisition_email
    ON candidates (requisition_id, lower(profile->>'email'))
    WHERE profile->>'email' IS NOT NULL;

-- Finding applications whose later steps never finished, without reading every row.
-- `profile->'intake'->>'complete'` is 'false' on a torn intake and absent on rows written
-- before intake tracking existed - the repair pass treats both as work to look at.
CREATE INDEX IF NOT EXISTS idx_candidates_intake_incomplete
    ON candidates (company_id)
    WHERE (profile->'intake'->>'complete') IS DISTINCT FROM 'true';
