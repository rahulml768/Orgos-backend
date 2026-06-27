-- =====================================
-- TRUSTED SOURCES + RSS FEEDS (reliable news)
-- Extends search_config so agents can be restricted to reputable sources only
-- (no fake/random news) and so we know which RSS feeds to pull daily news from.
-- =====================================

alter table search_config
    add column if not exists trusted_sources text[] default '{}',  -- domains, e.g. {blog.hubspot.com, searchenginejournal.com}
    add column if not exists rss_feeds text[] default '{}';        -- RSS urls to pull daily news from
