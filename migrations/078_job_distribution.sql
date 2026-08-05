-- Where each published role has been sent, and how far it got.
--
-- Without this table "distributed" is a claim nobody can check. A role publishes, some
-- adapters run, and the only record is a log line that scrolled away - so a board that
-- rejected the post looks identical to one that accepted it, and the first anyone hears
-- is that a role got no applicants.
--
-- One row per (requisition, channel), updated in place rather than appended: the useful
-- question is "where is this role now", not "how many times did we try". The attempt
-- history that matters is the `state` and `detail` of the current attempt.

CREATE TABLE IF NOT EXISTS job_distributions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    requisition_id uuid NOT NULL REFERENCES requisitions(id) ON DELETE CASCADE,
    -- Adapter key ('feed', 'linkedin', …). Never rename one in place: the history would
    -- silently re-attribute itself to a channel that never ran.
    channel text NOT NULL,
    -- listed         in a document a crawler can read; we do not know that it has
    -- submitted      handed to their API, awaiting their processing
    -- live           they confirmed it is published
    -- withdrawn      taken down at our request
    -- failed         the attempt was made and refused
    -- not_configured the channel exists but this workspace has not set it up
    --
    -- 'listed' and 'live' are kept apart on purpose. A feed-based channel can never
    -- honestly report 'live', because whether anyone crawled it is a fact about the
    -- crawler. Collapsing the two would let the board tell a recruiter their role is on
    -- Indeed when it is sitting in a document Indeed has never fetched.
    state text NOT NULL DEFAULT 'listed'
        CHECK (state IN ('listed','submitted','live','withdrawn','failed','not_configured')),
    detail text,
    -- Their id for the posting, once a push channel gives us one. Null for feeds.
    external_id text,
    url text,
    last_synced_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (requisition_id, channel)
);

CREATE INDEX IF NOT EXISTS idx_job_distributions_company
    ON job_distributions (company_id, last_synced_at DESC);

-- The question a support ticket starts with: which roles failed to go out anywhere?
CREATE INDEX IF NOT EXISTS idx_job_distributions_failed
    ON job_distributions (company_id)
    WHERE state IN ('failed', 'not_configured');
