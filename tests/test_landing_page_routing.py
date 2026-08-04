"""Landing-page ownership is a craft principle, not a keyword rewrite."""

from app.agents.brief_checks import (
    landing_page_request,
    correct_landing_page_role,
    LANDING_PAGE_OWNER_ROLE,
)
from app.agents.intent_router import ROLE_CATALOG, _roles_from_agents
from app.agents.marketing.director import MarketingDirector
from app.agents.marketing.content_writer import ContentWriter


def test_role_catalog_states_landing_page_ownership():
    assert "landing" in ROLE_CATALOG["demand_gen_specialist"].lower()
    assert "landing" in ROLE_CATALOG["creative_designer"].lower()
    assert "not" in ROLE_CATALOG["creative_designer"].lower()
    assert "not landing" in ROLE_CATALOG["content_writer"].lower()


def test_director_ownership_catalog_gives_pages_to_demand_gen():
    own = MarketingDirector._ROLE_OWNERSHIP
    assert "landing page" in own["demand_gen_specialist"].lower()
    assert "not full landing pages" in own["creative_designer"].lower()
    assert "not landing" in own["content_writer"].lower()


def test_blake_brief_does_not_claim_landing_pages():
    brief = ContentWriter._specialty_brief(ContentWriter.__new__(ContentWriter)).lower()
    assert "landing pages" in brief or "landing page" in brief
    assert "do not" in brief
    assert "sage" in brief or "demand_gen" in brief


def test_landing_page_request_detects_common_asks():
    assert landing_page_request("build a landing page for our webinar")
    assert landing_page_request("I want a homepage redesign")
    assert not landing_page_request("write a blog post about landing pages")


def test_wrong_roles_are_rewritten_to_sage():
    assert correct_landing_page_role("content_writer") == LANDING_PAGE_OWNER_ROLE
    assert correct_landing_page_role("creative_designer") == LANDING_PAGE_OWNER_ROLE
    assert correct_landing_page_role("seo_specialist") == "seo_specialist"


def test_live_roster_prefers_craft_ownership_over_thin_intro():
    """Router must see what Sage OWNS, not just 'You are Sage…'."""
    roles = _roles_from_agents([
        {
            "role": "demand_gen_specialist",
            "name": "Sage",
            "system_prompt": "You are Sage, the Demand Generation Specialist.",
        },
        {
            "role": "creative_designer",
            "name": "Jordan",
            "system_prompt": "You are Jordan, the Creative Designer.",
        },
    ])
    assert "landing" in roles["demand_gen_specialist"].lower()
    assert "Sage" in roles["demand_gen_specialist"]
    assert "not full landing pages" in roles["creative_designer"].lower()
    assert "Jordan" in roles["creative_designer"]
