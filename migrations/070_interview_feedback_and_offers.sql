-- Structured interview feedback, and offer letters.
--
-- Until now an interview was one number and one note, written onto the candidate's
-- scorecard by whoever moved the stage. That cannot answer the two questions a hiring
-- decision actually turns on: who assessed them, and did the panel agree.
--
-- An offer was a jsonb blob of terms with no document behind it, so the one artefact a
-- candidate ever signs did not exist in the system that produced it.

-- ── Interview feedback: one row per interviewer, per interview ────────────────

CREATE TABLE IF NOT EXISTS interview_feedback (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    candidate_id uuid NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    requisition_id uuid REFERENCES requisitions(id) ON DELETE SET NULL,
    -- Who assessed. Free text rather than a user FK because a panel here can mix people
    -- and agents, and an agent is not a row in users.
    interviewer text NOT NULL,
    interviewer_type text NOT NULL DEFAULT 'human'
        CHECK (interviewer_type IN ('human', 'agent')),
    round text,                                      -- e.g. 'screen', 'technical', 'final'
    overall_score numeric,                           -- 0..10
    recommendation text
        CHECK (recommendation IN ('strong_yes', 'yes', 'no', 'strong_no')),
    -- Per-competency ratings: [{name, score, notes}]. Free-form because the kit that
    -- defines the competencies lives on the requisition and changes per role.
    competencies jsonb NOT NULL DEFAULT '[]'::jsonb,
    notes text,
    submitted_at timestamptz DEFAULT now(),
    created_at timestamptz DEFAULT now()
);

-- One submission per interviewer per round: a second submission is an edit of the first,
-- not a second vote, and a panel that can be stuffed is not a panel.
CREATE UNIQUE INDEX IF NOT EXISTS idx_feedback_one_per_interviewer
    ON interview_feedback(candidate_id, lower(interviewer), coalesce(round, ''));

CREATE INDEX IF NOT EXISTS idx_feedback_candidate ON interview_feedback(candidate_id);
CREATE INDEX IF NOT EXISTS idx_feedback_company ON interview_feedback(company_id, created_at);

-- ── Interview kit: what this role is actually assessed on ────────────────────
-- Lives on the requisition because the bar is a property of the role, not of one panel.

ALTER TABLE requisitions
    ADD COLUMN IF NOT EXISTS interview_kit jsonb NOT NULL DEFAULT '{}'::jsonb;

-- ── Offer letters ────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS offer_letters (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    candidate_id uuid NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    requisition_id uuid REFERENCES requisitions(id) ON DELETE SET NULL,
    version int NOT NULL DEFAULT 1,                  -- a renegotiated offer is v2, not an edit
    terms jsonb NOT NULL DEFAULT '{}'::jsonb,        -- only what a human supplied - never invented
    body_html text,
    -- Blank terms are recorded as blank and listed here. A letter that quietly filled in
    -- a salary would be the single most damaging thing this system could generate.
    missing_fields jsonb NOT NULL DEFAULT '[]'::jsonb,
    status text NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'sent', 'accepted', 'declined', 'withdrawn')),
    created_by text,
    sent_at timestamptz,
    responded_at timestamptz,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_offers_candidate ON offer_letters(candidate_id, version DESC);
CREATE INDEX IF NOT EXISTS idx_offers_company ON offer_letters(company_id, status);
