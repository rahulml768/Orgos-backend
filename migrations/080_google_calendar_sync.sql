-- Two calendars, one diary.
--
-- The company calendar in here has always been the only one this product could see: an
-- interview slot written by the hiring pipeline existed in OrgOS and nowhere else, so the
-- person meant to attend it found out by being told, and a slot could be offered at a time
-- they were already busy. Meanwhile every real meeting they had lived in Google.
--
-- These columns are what lets one row stand for one meeting across both systems:
--
--   external_source        which system the row came from ('google'), NULL = ours alone
--   external_id            that system's id for it - the join key every sync depends on
--   external_calendar_id   which calendar in that account (people have several)
--   external_link          the event as the provider shows it (htmlLink)
--   external_hangout_link  the video link, when one was minted with the event
--   external_updated_at    the provider's own last-modified, for deciding who wins
--   external_synced_at     when we last reconciled it
--
-- The unique index is the important one. Without it a re-sync that runs twice - a retry, a
-- second tab, a cron overlapping itself - writes the same meeting again, and a diary that
-- shows every interview twice is one nobody trusts a third time.

ALTER TABLE marketing_calendar_items
    ADD COLUMN IF NOT EXISTS external_source text,
    ADD COLUMN IF NOT EXISTS external_id text,
    ADD COLUMN IF NOT EXISTS external_calendar_id text,  
    ADD COLUMN IF NOT EXISTS external_link text,
    ADD COLUMN IF NOT EXISTS external_hangout_link text,
    ADD COLUMN IF NOT EXISTS external_updated_at timestamptz,
    ADD COLUMN IF NOT EXISTS external_synced_at timestamptz;

CREATE UNIQUE INDEX IF NOT EXISTS idx_mcal_external_identity
    ON marketing_calendar_items(company_id, external_source, external_id)
    WHERE external_source IS NOT NULL AND external_id IS NOT NULL;

-- Disconnect has to find every row that came from a provider, and a sweep that scans the
-- whole calendar to find them is a sweep that gets slower exactly as it matters more.
CREATE INDEX IF NOT EXISTS idx_mcal_external_source
    ON marketing_calendar_items(company_id, external_source)
    WHERE external_source IS NOT NULL;

-- 'event' is not in the original content-type vocabulary (post/email/campaign/blog/other)
-- because this calendar was built for content slots. A meeting is not a content slot, and
-- calling one an 'other' post is how it ends up in a publishing report.
-- No CHECK constraint exists on the column, so nothing needs dropping - this comment is
-- the record that 'event' is deliberate rather than a typo somebody should tidy up.
COMMENT ON COLUMN marketing_calendar_items.content_type IS
    'post | email | campaign | blog | event | other. ''event'' is a real meeting '
    '(interview, call) rather than something to be published.';
