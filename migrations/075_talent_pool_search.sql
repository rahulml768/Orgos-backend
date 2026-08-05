-- Make the talent pool searchable at company scale.
--
-- `search_talent` used to fetch two hundred pool records and scan their profile text in
-- Python. At a hundred thousand candidates that does not get slow - it gets WRONG: the
-- person being searched for is outside the page that was fetched, so the search returns
-- nothing and a recruiter concludes the pool is empty. Correctness, not latency, is the
-- reason this index exists.
--
-- Trigram indexes rather than a tsvector because the queries are substring queries:
-- recruiters type "postgres", "chandi", half an email address. Full-text search stems and
-- tokenises, which answers a different question and would miss all three.

CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- The columns a person is found by.
CREATE INDEX IF NOT EXISTS idx_listings_title_trgm
    ON marketplace_listings USING gin (title gin_trgm_ops);

CREATE INDEX IF NOT EXISTS idx_listings_email_trgm
    ON marketplace_listings USING gin (contact_email gin_trgm_ops);

-- The two free-text fields inside the jsonb profile. Expression indexes, because that is
-- what `profile->>'resume_text' ILIKE '%…%'` will actually plan against - an index on the
-- whole jsonb column would not be used by these predicates.
CREATE INDEX IF NOT EXISTS idx_listings_resume_text_trgm
    ON marketplace_listings USING gin ((profile->>'resume_text') gin_trgm_ops);

CREATE INDEX IF NOT EXISTS idx_listings_location_trgm
    ON marketplace_listings USING gin ((profile->>'location') gin_trgm_ops);

-- Every search is scoped to one company first; this keeps that filter cheap before the
-- trigram work starts.
CREATE INDEX IF NOT EXISTS idx_listings_company_created
    ON marketplace_listings (company_id, created_at DESC);

-- ── Structured résumé fields ─────────────────────────────────────────────────
-- The parser writes profile.parsed = {skills, employment_history, education,
-- certifications, languages, total_experience_years, current_title}. Skills are the one
-- filter recruiters reach for constantly, so they get their own index; the rest are read
-- with the record and do not need one until something filters on them.

CREATE INDEX IF NOT EXISTS idx_listings_parsed_skills
    ON marketplace_listings USING gin ((profile->'parsed'->'skills') jsonb_path_ops);

-- Note on the next order of magnitude: past roughly a million pool records, or the day
-- "find me people LIKE this one" is asked, trigram matching stops being the right tool
-- and this becomes a pgvector column with an embedding of the résumé. The service already
-- funnels every search through ListingRepository.search, so that change lands in one
-- method rather than across the pipeline.
