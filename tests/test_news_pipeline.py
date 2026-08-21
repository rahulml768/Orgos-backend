"""Full news fetch_for_company pipeline - mocks HTTP (RSS), full-text extraction,
profile and the DB write. Tests parse -> exclude -> score -> dedupe -> save with
zero network / zero DB / zero cost."""
import httpx
from datetime import datetime, timezone
from email.utils import format_datetime
import app.services.social.news_service as nsm
from app.services.social.news_service import NewsService

# Use "now" so the recency boost is deterministic regardless of when the test runs.
_NOW_RFC = format_datetime(datetime.now(timezone.utc))
RSS = ("""<?xml version="1.0"?>
<rss version="2.0"><channel>
<item><title>B2B SaaS lead generation playbook</title><description>good stuff</description>
<link>http://x/1</link><pubDate>%(d)s</pubDate></item>
<item><title>B2B SaaS Lead Generation Playbook!</title><description>dup</description>
<link>http://x/1b</link><pubDate>%(d)s</pubDate></item>
<item><title>B2C fashion retail trends</title><description>off topic</description>
<link>http://x/2</link><pubDate>%(d)s</pubDate></item>
</channel></rss>""" % {"d": _NOW_RFC}).encode()

PROFILE = {
    "name": "Acme", "industry": "B2B SaaS",
    "target_audience": [], "target_markets": [], "competitors": [], "goals": [],
    "must_include": [], "must_exclude": ["B2C", "fashion"], "max_age_days": 30,
    "trusted_sources": [], "rss_feeds": ["http://feed"],
}


def _wire(monkeypatch, captured):
    monkeypatch.setattr(nsm, "_http_get", lambda url: httpx.Response(200, content=RSS))
    monkeypatch.setattr(NewsService, "_extract_fulltext", staticmethod(lambda url: "FULL ARTICLE TEXT"))
    ns = NewsService()
    monkeypatch.setattr(ns._cfg, "get", lambda cid: {"rss_feeds": ["http://feed"]})
    monkeypatch.setattr(ns._search, "profile", lambda cid: PROFILE)
    monkeypatch.setattr(ns._news, "upsert_many",
                        lambda cid, items: (captured.extend(items), len(items))[1])
    return ns


def test_excludes_offtopic_and_dedupes(monkeypatch):
    saved = []
    ns = _wire(monkeypatch, saved)
    res = ns.fetch_for_company("c1")
    titles = [s["title"] for s in saved]
    # B2C/fashion excluded; the two near-duplicate B2B titles collapse to one
    assert not any("B2C" in t or "fashion" in t for t in titles)
    assert sum("Lead Generation" in t or "lead generation" in t for t in titles) == 1
    assert res["saved"] == len(saved)


def test_industry_match_and_recency_scored(monkeypatch):
    saved = []
    ns = _wire(monkeypatch, saved)
    ns.fetch_for_company("c1")
    assert saved, "expected at least one saved article"
    # industry(30) + recency(15) = 45
    assert saved[0]["relevance_score"] >= 45


def test_top_articles_enriched_with_fulltext(monkeypatch):
    saved = []
    ns = _wire(monkeypatch, saved)
    ns.fetch_for_company("c1")
    assert saved[0]["summary"] == "FULL ARTICLE TEXT"


def test_no_feeds_short_circuits(monkeypatch):
    ns = NewsService()
    monkeypatch.setattr(ns._cfg, "get", lambda cid: {"rss_feeds": []})
    assert ns.fetch_for_company("c1") == {"feeds": 0, "fetched": 0, "saved": 0}
