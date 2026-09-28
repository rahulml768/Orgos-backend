"""Shared fixtures + a real-company fixture for integration tests."""
import os
import sys
import pytest

# Ensure the app package is importable when running pytest from the repo root.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Tests never score with a developer's detector or run the predictability pass: with
# AI_DETECTOR_PROVIDER=local in .env, every real quality gate in a test would load GPT-2
# and send each paragraph to DeepSeek. Set before app.core.config reads .env, which does
# not override what is already in the environment.
os.environ["AI_DETECTOR_PROVIDER"] = ""
os.environ["PREDICTABILITY_PASS"] = "off"


@pytest.fixture
def acme_profile():
    """A fully-populated search profile (matches ContextualSearch.profile output)."""
    return {
        "name": "Acme SaaS",
        "industry": "B2B SaaS",
        "target_audience": ["CTOs", "data teams"],
        "target_markets": ["Germany", "India"],
        "competitors": ["HubSpot", "Salesforce"],
        "goals": ["lead generation", "SEO"],
        "must_include": ["B2B SaaS"],
        "must_exclude": ["B2C", "fashion", "retail"],
        "max_age_days": 30,
        "trusted_sources": ["blog.hubspot.com"],
        "rss_feeds": [],
    }


@pytest.fixture
def sample_html():
    """A small HTML page with internal + external links for crawler tests."""
    return """
    <html><body>
      <a href="/about">About</a>
      <a href="/pricing">Pricing</a>
      <a href="/product/features">Features</a>
      <a href="/blog/post-1">Blog</a>
      <a href="https://twitter.com/acme">Twitter</a>
      <a href="https://acme.com/contact">Contact</a>
      <a href="/about#team">About anchor dup</a>
      <p>Acme builds analytics for B2B SaaS teams.</p>
    </body></html>
    """


# ── Integration support (real DB) ──
TEST_COMPANY_ID = "803fdd84-81d3-47e0-a858-bf4e8bbbd06d"


@pytest.fixture
def company_id():
    return TEST_COMPANY_ID


@pytest.fixture
def company():
    return {"id": TEST_COMPANY_ID, "name": "Nucleo Analytics", "industry": "marketing, sales"}


@pytest.fixture
def ceo():
    """A CeoAgent instance - construction doesn't hit the DB, so pure-logic
    methods (grounding, anomaly, verification routing) can be tested offline."""
    from app.agents.ceo.agent import CeoAgent
    return CeoAgent(TEST_COMPANY_ID)
