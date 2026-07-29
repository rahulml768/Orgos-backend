"""Landing-page ownership is a craft principle, not a keyword rewrite."""

from app.agents.intent_router import ROLE_CATALOG, _roles_from_agents
from app.agents.marketing.director import MarketingDirector


def test_role_catalog_states_landing_page_ownership():
    assert "landing" in ROLE_CATALOG["demand_gen_specialist"].lower()
    assert "landing" in ROLE_CATALOG["creative_designer"].lower()
    assert "not" in ROLE_CATALOG["creative_designer"].lower()


def test_director_ownership_catalog_gives_pages_to_demand_gen():
    own = MarketingDirector._ROLE_OWNERSHIP
    assert "landing page" in own["demand_gen_specialist"].lower()
    assert "not full landing pages" in own["creative_designer"].lower()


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
