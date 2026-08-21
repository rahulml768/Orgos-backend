"""Pure-logic tests for the news pipeline."""
from datetime import datetime, timezone, timedelta
from app.services.social.news_service import NewsService, _clean


# ── dedupe ──

def test_dedupe_removes_near_duplicate_titles():
    items = [
        {"title": "Google rolls out new SEO ranking update", "url": "a/1", "relevance_score": 50},
        {"title": "Google Rolls Out New SEO Ranking Update!", "url": "b/2", "relevance_score": 70},
        {"title": "Meta launches new ad format", "url": "c/3", "relevance_score": 40},
    ]
    out = NewsService._dedupe(items)
    assert len(out) == 2


def test_dedupe_keeps_higher_score():
    items = [
        {"title": "Same headline here", "url": "a", "relevance_score": 30},
        {"title": "Same headline here", "url": "b", "relevance_score": 90},
    ]
    out = NewsService._dedupe(items)
    assert len(out) == 1
    assert out[0]["relevance_score"] == 90


def test_dedupe_keeps_distinct():
    items = [
        {"title": "Apple ships new chip", "url": "a", "relevance_score": 10},
        {"title": "Climate report released", "url": "b", "relevance_score": 10},
    ]
    assert len(NewsService._dedupe(items)) == 2


# ── recency boost ──

def test_recency_boost_fresh():
    pub = datetime.now(timezone.utc) - timedelta(hours=10)
    assert NewsService._recency_boost(pub) == 15


def test_recency_boost_week():
    pub = datetime.now(timezone.utc) - timedelta(days=5)
    assert NewsService._recency_boost(pub) == 8


def test_recency_boost_old():
    pub = datetime.now(timezone.utc) - timedelta(days=40)
    assert NewsService._recency_boost(pub) == 0


def test_recency_boost_none():
    assert NewsService._recency_boost(None) == 0


def test_recency_boost_naive_datetime():
    # naive datetime should be treated as UTC, not crash
    pub = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
    assert NewsService._recency_boost(pub) == 15


# ── helpers ──

def test_domain_extraction():
    assert NewsService._domain("https://www.searchenginejournal.com/feed/") == "searchenginejournal.com"


def test_clean_strips_html_and_unescapes():
    assert _clean("<p>Hello &amp; welcome</p>") == "Hello & welcome"
