-- Talent pool: one record per person, across every role they ever apply to.
--
-- Until now each application created its own candidate row with nothing tying it to the
-- last one, so someone who applied to three roles appeared as three strangers and the
-- recruiter had no way to know they had already been screened - or already rejected.
--
-- The pool is not a new table: marketplace_listings has always been it, and
-- candidates.listing_id has always been the link. What was missing is the one thing that
-- identifies a person reliably enough to match on - their email.

ALTER TABLE marketplace_listings
    ADD COLUMN IF NOT EXISTS contact_email text;

-- Backfill from where applications have been putting it all along.
-- Deliberately only the earliest listing per (company, email): a later duplicate keeps
-- its profile intact and simply stays unlinked, which is honest about pre-existing data
-- rather than merging two rows we cannot prove are the same person. New applications
-- match the canonical row from here on.
WITH ranked AS (
    SELECT id,
           company_id,
           lower(btrim(profile->>'email')) AS email,
           row_number() OVER (
               PARTITION BY company_id, lower(btrim(profile->>'email'))
               ORDER BY created_at
           ) AS n
    FROM marketplace_listings
    WHERE contact_email IS NULL
      AND btrim(coalesce(profile->>'email', '')) <> ''
)
UPDATE marketplace_listings l
SET contact_email = r.email
FROM ranked r
WHERE l.id = r.id AND r.n = 1;

-- One person, one pool record, per company. Partial so the agent/vendor listings that
-- have no contact email are unaffected.
CREATE UNIQUE INDEX IF NOT EXISTS idx_listings_contact_email
    ON marketplace_listings(company_id, contact_email)
    WHERE contact_email IS NOT NULL;

-- Walking a person's history means asking for every candidate row sharing their listing.
CREATE INDEX IF NOT EXISTS idx_candidates_listing
    ON candidates(listing_id)
    WHERE listing_id IS NOT NULL;
