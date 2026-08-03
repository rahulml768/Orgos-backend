-- Public careers page + inbound applications.
--
-- A requisition is an internal record: it can be open, sourcing, or half-drafted, and
-- none of that should be readable by the internet. Publishing is therefore a separate,
-- deliberate act (published_at + a stable public_slug) rather than a side effect of the
-- status column - the same discipline blog posts and landing pages already follow.
--
-- The careers copy is kept apart from role_spec on purpose. role_spec is what the HR
-- agents screen against (must-haves, success signal, internal notes); public_description
-- is what a stranger reads. Publishing the first as the second would leak the bar.

ALTER TABLE requisitions
    ADD COLUMN IF NOT EXISTS public_slug text,
    ADD COLUMN IF NOT EXISTS published_at timestamptz,
    ADD COLUMN IF NOT EXISTS public_description text,
    ADD COLUMN IF NOT EXISTS location text,
    ADD COLUMN IF NOT EXISTS employment_type text;

-- One slug per company: a second job at a live URL would silently replace the first in
-- every link already pointing there.
CREATE UNIQUE INDEX IF NOT EXISTS idx_requisitions_public_slug
    ON requisitions(company_id, public_slug)
    WHERE public_slug IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_requisitions_published
    ON requisitions(company_id, published_at)
    WHERE published_at IS NOT NULL;

-- Applications arrive as ordinary candidates (kind 'human', source 'careers'), so they
-- land in the same pipeline the HR team already works - no second inbox to check.
CREATE INDEX IF NOT EXISTS idx_candidates_source
    ON candidates(requisition_id, source);
