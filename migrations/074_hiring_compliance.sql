-- Hiring compliance: bias auditing, consent, retention and erasure.
--
-- Three obligations land on any product that screens job applicants automatically:
-- an audit showing the tool does not select one group over another (NYC Local Law 144),
-- a lawful basis and a deletion path for the personal data it holds (UK/EU GDPR), and
-- a notice telling applicants the tool was used. This migration is the storage half.
--
-- The design decision that matters is the FIRST TABLE BEING A SEPARATE TABLE.
-- Demographic answers cannot sit on `candidates`, because everything that screens a
-- candidate reads that row: the résumé text, the profile, the scorecard. A column there
-- would be one careless `select *` away from becoming an input to the decision it exists
-- to audit - and the audit would then be measuring a system that had read its own answer
-- sheet. Kept apart, it can only be joined deliberately, by the auditor.

-- ── Voluntary self-identification ────────────────────────────────────────────
-- Every field is nullable and "declined" is a first-class answer, because it is not a
-- form anyone may be required to complete. Answers are never shown on the hiring board.

CREATE TABLE IF NOT EXISTS candidate_demographics (
    candidate_id uuid PRIMARY KEY REFERENCES candidates(id) ON DELETE CASCADE,
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    -- Free text rather than CHECK constraints: the reportable categories differ by
    -- jurisdiction (NYC, EEOC, UK) and a schema that hard-codes one country's list
    -- silently mislabels applicants everywhere else. Values are validated in the service
    -- against the category set the company is reporting under.
    gender text,
    race_ethnicity text,
    disability text,
    veteran_status text,
    -- Which question set produced these answers, so an audit run next year can tell
    -- whether it is comparing like with like after the form changes.
    scheme text NOT NULL DEFAULT 'nyc_ll144_v1',
    collected_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_candidate_demographics_company
    ON candidate_demographics(company_id);

-- ── Erasure log ──────────────────────────────────────────────────────────────
-- A GDPR erasure removes the person; it must not remove the fact that hiring happened.
-- Selection counts already reported in a bias audit cannot silently change because
-- someone exercised a data right afterwards, so the tombstone keeps exactly the
-- non-identifying facts an audit needs and nothing that points back at a human.

CREATE TABLE IF NOT EXISTS candidate_erasures (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    -- Deliberately NOT a foreign key: the candidate row may itself be deleted later,
    -- and a tombstone that disappears with its subject records nothing.
    candidate_id uuid NOT NULL,
    requisition_id uuid,
    -- 'request' = the person asked; 'retention' = the policy clock ran out.
    reason text NOT NULL DEFAULT 'request',
    requested_by text,
    -- What survived: stage reached and whether they were hired, for the audit trail.
    final_stage text,
    resume_deleted boolean NOT NULL DEFAULT false,
    erased_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_candidate_erasures_company
    ON candidate_erasures(company_id, erased_at DESC);

-- ── Consent ──────────────────────────────────────────────────────────────────
-- Consent lives in candidates.profile.consent as JSON: {given_at, policy_version, text,
-- source}. It is written in the same statement that creates the candidate, so a row can
-- never exist without the basis on which it was collected - which a separate table,
-- written a moment later, could not guarantee.
