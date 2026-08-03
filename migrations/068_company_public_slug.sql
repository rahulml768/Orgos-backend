-- A public identity for a company, so its careers page has an address of its own.
--
-- Hiring is per-company: every workspace runs its own requisitions and its own pipeline,
-- so every workspace needs its own careers page. Until now the only public handle a
-- company had was its uuid, which is both ugly in a URL a candidate is asked to trust and
-- an internal id we would rather not hand out. public_slug is that handle.

ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS public_slug text;

CREATE UNIQUE INDEX IF NOT EXISTS idx_companies_public_slug
    ON companies(public_slug)
    WHERE public_slug IS NOT NULL;

-- Backfill from the company name. Two companies can legitimately share a name, so the
-- second one onwards gets a numbered suffix rather than losing the row to the unique
-- index. Companies whose name has no usable characters keep a null slug and get one
-- minted the first time they publish a role.
WITH slugged AS (
    SELECT id,
           btrim(lower(regexp_replace(name, '[^a-zA-Z0-9]+', '-', 'g')), '-') AS base,
           row_number() OVER (
               PARTITION BY btrim(lower(regexp_replace(name, '[^a-zA-Z0-9]+', '-', 'g')), '-')
               ORDER BY created_at
           ) AS n
    FROM companies
    WHERE public_slug IS NULL
)
UPDATE companies c
SET public_slug = CASE WHEN s.n = 1 THEN s.base ELSE s.base || '-' || s.n END
FROM slugged s
WHERE c.id = s.id AND s.base <> '';
