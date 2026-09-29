"""Pure-logic tests for contextual search (no DB/network)."""
from app.services.memory.contextual_search import ContextualSearch, _age_to_range


cs = ContextualSearch()


# ── enrich ──

def test_enrich_appends_industry(acme_profile):
    q, _ = cs.enrich("marketing news", acme_profile)
    assert "B2B SaaS" in q


def test_enrich_dedupes_industry_and_must_include(acme_profile):
    # industry == must_include here ("B2B SaaS") → must not duplicate
    q, _ = cs.enrich("marketing news", acme_profile)
    assert q.lower().count("b2b saas") == 1


def test_enrich_skips_term_already_in_query(acme_profile):
    q, _ = cs.enrich("best B2B SaaS tools", acme_profile)
    assert q.lower().count("b2b saas") == 1


def test_enrich_recency_now(acme_profile):
    _, r = cs.enrich("marketing news today", acme_profile)
    assert r == "week"


def test_enrich_recency_soon(acme_profile):
    _, r = cs.enrich("latest seo trends", acme_profile)
    assert r == "month"


def test_enrich_recency_only_for_time_sensitive_queries(acme_profile):
    # A plain lookup searches the whole web: forcing the profile's freshness window on
    # every query turned "what does <competitor> do" into last month's news and dropped
    # the competitor's own site (see ContextualSearch.enrich).
    assert cs.enrich("content strategy", acme_profile)[1] is None
    # Asked for what is recent, the profile's window applies (30 days -> month).
    assert cs.enrich("latest content strategy trends", acme_profile)[1] == "month"
    assert cs.enrich("what launched this week", acme_profile)[1] == "week"


# ── alignment_score ──

def test_alignment_full_match(acme_profile):
    s = cs.alignment_score("B2B SaaS report for CTOs in Germany", acme_profile)
    assert s == 70  # industry 30 + audience 20 + market 20


def test_alignment_competitor_and_goal(acme_profile):
    s = cs.alignment_score("HubSpot announces lead generation features", acme_profile)
    assert s == 30  # competitor 15 + goal 15


def test_alignment_none(acme_profile):
    assert cs.alignment_score("a recipe for pasta", acme_profile) == 0


def test_alignment_capped(acme_profile):
    s = cs.alignment_score("B2B SaaS CTOs Germany lead generation HubSpot", acme_profile)
    assert s == 100  # 30+20+20+15+15 = 100, capped


# ── exclude ──

def test_excluded_true(acme_profile):
    assert cs._excluded("B2C fashion retail trends", acme_profile) is True


def test_excluded_false(acme_profile):
    assert cs._excluded("enterprise SaaS analytics", acme_profile) is False


# ── recency window mapping ──

def test_age_to_range():
    assert _age_to_range(5) == "week"
    assert _age_to_range(20) == "month"
    assert _age_to_range(200) == "year"
    assert _age_to_range(0) is None
