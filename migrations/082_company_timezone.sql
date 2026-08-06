-- What time it is where the company actually is.
--
-- Everything scheduled in this product has been running on the server's clock, which on
-- Render is UTC. The daily briefing and the proactive check-in are both gated on "is it
-- past 08:00" - so a founder in Asia/Kolkata got their MORNING check-in at 1:30pm, and one
-- in California got theirs at 1am. The feature works; it just arrives at the wrong end of
-- the day, which for a morning briefing is the same as not working.
--
-- A zone per company rather than per user on purpose: the briefing is about the company,
-- it goes to the workspace channel as well as the owner's inbox, and a company has one
-- working day even when its people do not.
--
-- NULL means nobody has said. Nothing guesses: the fallback is UTC, and the settings
-- screen offers the browser's own zone as a suggestion the owner confirms - the same rule
-- the interview hours follow, for the same reason.

ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS timezone text;

COMMENT ON COLUMN companies.timezone IS
    'IANA zone (e.g. Asia/Kolkata) for scheduled work: daily briefing, proactive review, '
    'weekly roster. NULL = never recorded; callers fall back to UTC rather than guessing.';
