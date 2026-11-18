"""A brand strategy is written from what the company is - the founder's words, the facts read off its site,
public knowledge for a well-known company - with the home page read last, and checked against the same
sources. Services firms are not platforms, a business model is not a category, and proof is what the site
shows, one kind at a time. Pure and mocked: no database, no model, no network."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.agents.marketing import brand_strategist as bs
from app.agents.marketing.brand_strategist import BrandStrategist


AGENCY_LIKE = {
    "title": "Digital Marketing & Technology Company | Our Agency",
    "meta_description": "Driving Growth Through Digital Marketing & Technology",
    "summary": (
        "Our Agency helps businesses grow through strategic digital marketing, "
        "custom website development, mobile applications, AI-Powered solutions. "
        "Schedule a Free Consultation. 2400 + Happy Customers. Client Success Stories. "
        "Case Studies. What They Say About Our Company?"
    ),
}


def test_business_model_detects_services_agency():
    assert BrandStrategist._business_model_from_evidence(AGENCY_LIKE) == "services"


def test_business_model_detects_product():
    own = {"summary": "Our SaaS platform dashboard. Sign up for a free trial. Pricing plans."}
    assert BrandStrategist._business_model_from_evidence(own) == "product"


def test_a_services_firm_called_a_platform_is_put_right_in_its_own_words():
    leaked = {
        "company_category": "Growth Acceleration Platform for SMBs",
        "company_positioning": "We're not vendors; we're the single platform that unifies data.",
        "messaging_hierarchy": {"primary_message": "The Growth Acceleration Platform that unifies marketing"},
        "elevator_pitch": "Our platform helps SMBs grow.",
        "taglines": ["One Platform. All Growth Levers."],
        "proof_strategy": {"allowed_social_proof": ["Founder story"],
                           "not_allowed": ["Customer testimonials", "specific client counts"]},
    }
    fixed = BrandStrategist._ground_profile_to_evidence(leaked, AGENCY_LIKE)
    assert fixed["company_category"] == "Growth Acceleration Partner for SMBs"
    assert fixed["company_positioning"] == "We're not vendors; we're the single partner that unifies data."
    assert fixed["messaging_hierarchy"]["primary_message"] == "The Growth Acceleration Partner that unifies marketing"
    assert fixed["taglines"] == ["One Partner. All Growth Levers."]
    assert fixed["category_is_not"][-1]["category"] == "Software platform"
    allowed = " ".join(fixed["proof_strategy"]["allowed_social_proof"]).lower()
    assert "testimonial" in allowed and "case stud" in allowed and "counts" in allowed
    assert fixed["proof_strategy"]["not_allowed"] == [
        "Unverified percentages, guarantees, or invented performance claims"]


def test_no_stock_strategy_is_stamped_on_a_services_firm():
    """A stock category, message and taglines written for one marketing agency - with its name in them -
    were stamped on every services firm whose strategy was missing a field."""
    fixed = BrandStrategist._ground_profile_to_evidence({"company_category": ""}, AGENCY_LIKE)
    dumped = json.dumps(fixed).lower()
    assert fixed["company_category"] == "" and "taglines" not in fixed
    assert "growth partner for smbs" not in dumped and "growth, unified" not in dumped
    assert "messaging_hierarchy" not in fixed


def test_ground_respects_founder_platform_steer():
    leaked = {"company_category": "Growth Acceleration Platform for SMBs"}
    fixed = BrandStrategist._ground_profile_to_evidence(
        leaked, AGENCY_LIKE, notes="We intend to own the growth acceleration platform category")
    assert fixed["company_category"] == "Growth Acceleration Platform for SMBs"


PRODUCT_LIKE = {
    "title": "Our Co - AI employees for marketing, sales & reporting",
    "meta_description": "AI employees for marketing, sales and reporting. They write your content, run SEO, "
                        "reach prospects and report weekly, with your sign-off on what matters.",
    "h2_sample": ["Don't build agents. Build organizations.", "Hire an organization, not a pile of bots."],
}


def test_a_product_that_does_seo_is_not_an_agency():
    assert BrandStrategist._business_model_from_evidence(PRODUCT_LIKE) != "services"
    with_nav = {**PRODUCT_LIKE, "summary": "Log in. Get started. Free during early access."}
    assert BrandStrategist._business_model_from_evidence(with_nav) == "product"


def test_a_product_keeps_its_own_category():
    fixed = BrandStrategist._ground_profile_to_evidence(
        {"company_category": "AI growth team platform for founders"}, PRODUCT_LIKE)
    assert fixed["company_category"] == "AI growth team platform for founders"


AGENCY_TOOL_LIKE = {
    "company_name": "Work Desk",
    "title": "Work Desk - All-in-One Agency Work Management Platform",
    "meta_description": "Work Desk brings everything your agency needs into one workspace - tasks, "
                        "projects, clients, communication and reports.",
    "summary": "Start free trial. Pricing plans from $24. Log in. Client portals for your clients.",
}


def test_a_product_for_agencies_is_not_an_agency():
    assert BrandStrategist._business_model_from_evidence(AGENCY_TOOL_LIKE) == "product"
    fixed = BrandStrategist._ground_profile_to_evidence(
        {"company_category": "Agency work-management platform",
         "company_positioning": "The one platform an agency runs on."}, AGENCY_TOOL_LIKE)
    assert fixed["company_category"] == "Agency work-management platform"
    assert "partner" not in fixed["company_positioning"].lower()


def test_a_review_feature_is_not_reviews_and_proof_is_allowed_kind_by_kind():
    tool = {**AGENCY_TOOL_LIKE, "site_facts": "- Clients review and approve deliverables in the portal."}
    fixed = BrandStrategist._ground_profile_to_evidence({"proof_strategy": {}}, tool)
    assert fixed["proof_strategy"]["allowed_social_proof"] == []
    quoted = {**tool, "site_facts": "- Testimonials from three design studios.\n- 140 agencies use it."}
    allowed = BrandStrategist._ground_profile_to_evidence({"proof_strategy": {}}, quoted)[
        "proof_strategy"]["allowed_social_proof"]
    assert allowed == ["Published client testimonials and reviews",
                       "Client/customer counts published on the site (as written, not inflated)"]


def test_proof_the_sources_do_not_show_is_moved_to_not_allowed():
    tool = {**AGENCY_TOOL_LIKE, "site_facts": "- Trusted by 500+ teams and agencies worldwide."}
    fixed = BrandStrategist._ground_profile_to_evidence({"proof_strategy": {
        "allowed_social_proof": ["Testimonials from existing agency users", "Case studies showing efficiency gains",
                                 "Press mentions of the AI features", "Founder's story"],
        "not_allowed": []}}, tool)
    assert fixed["proof_strategy"]["allowed_social_proof"] == [
        "Founder's story", "Client/customer counts published on the site (as written, not inflated)"]
    assert fixed["proof_strategy"]["not_allowed"] == [
        "Testimonials or reviews - none are published", "Case studies - none are published",
        "Press mentions - none are shown", "Unverified percentages, guarantees, or invented performance claims"]
    # Public knowledge counts as a source for a well-known company.
    known = {**tool, "public_knowledge": "Its products have won design awards for decades."}
    allowed = BrandStrategist._ground_profile_to_evidence(
        {"proof_strategy": {"allowed_social_proof": ["Design awards"]}}, known)["proof_strategy"]["allowed_social_proof"]
    assert "Design awards" in allowed


def test_source_names_never_reach_the_strategy_text():
    out = BrandStrategist._without_source_tags({"objections": [
        {"objection": "Lock-in?", "response": "A 14-day free trial, no card needed (home_page_today)."}],
        "taglines": ["Just move. (public knowledge)"], "core_worldview": "Plain (site_facts) words."})
    assert out == {"objections": [{"objection": "Lock-in?", "response": "A 14-day free trial, no card needed."}],
                   "taglines": ["Just move."], "core_worldview": "Plain words."}


@pytest.mark.parametrize("category,bare", [
    ("product", True), ("Product / SaaS / platform", True), ("", True), ("Retailer", True),
    ("physical goods brand", False), ("Sportswear brand for every athlete", False),
    ("Agency work-management platform", False), ("services & software", True),
])
def test_a_business_model_is_not_a_category(category, bare):
    assert bs._is_bare(category) is bare


# ── written from the sources, checked against them ──────────────────────────────

HOME_PAGE = {"title": "Our Co - Shop", "summary": "New: the Model Nine trail shoe. Free delivery this weekend."}


def strategist(monkeypatch, replies, known=None):
    s = BrandStrategist.__new__(BrandStrategist)
    s.company_id, s.node = "co", {"name": "Sterling", "role": "brand_strategist"}
    s._agents = SimpleNamespace(get_company=lambda cid: {
        "name": "Our Co", "website": "https://ourco.example", "industry": "Sportswear",
        "description": "We make running and training gear for everyday athletes.",
        "knowledge": "- Our Co sells shoes, clothing and equipment for running, training and team sports."})
    s._recall_brand_profile = lambda: {"company_category": "trail shoe retailer", "meta": {"strategy_version": 3}}
    s._crawl_for_brand = lambda url: dict(HOME_PAGE)
    s._company_name = lambda: "Our Co"
    s._save_brand_profile = lambda p: saved.append(p)
    s._publish_table = s._auto_save = lambda *a, **k: None
    saved, calls = [], []
    replies = iter(replies)
    s._llm_json_ctx = lambda instruction, **k: calls.append((instruction, k)) or next(replies)
    monkeypatch.setattr("app.services.content.founder_voice.as_source", lambda cid: "")
    monkeypatch.setattr("app.services.departments.public_knowledge.company_profile",
                        lambda name, site, market="": {"known": True, "facts": known} if known else {})
    checked = []
    monkeypatch.setattr("app.services.departments.marketing_setup.check_fields",
                        lambda record, evidence, note="": checked.append((dict(record), evidence)) or record)
    return s, calls, saved, checked


STRATEGY = {"company_category": "Product / SaaS / platform", "company_positioning": "Gear for every athlete.",
            "messaging_hierarchy": {"primary_message": "Train in gear made for it."},
            "category_is_not": [{"category": "Multi-brand marketplace", "why_not": "It sells only its own gear."}]}


def test_the_strategy_is_written_from_what_the_company_is_and_checked_against_the_same_sources(monkeypatch):
    s, calls, saved, checked = strategist(
        monkeypatch, [dict(STRATEGY), {"company_category": "Everyday athletic gear brand"}],
        known=["Sells through its own stores and website"])
    result, _ = s._set_brand_strategy({})
    prompt, kwargs = calls[0]
    assert "READ THE SOURCES FOR WHAT THE COMPANY IS" in prompt and "(c) physical goods" in prompt
    assert kwargs["include_company_context"] is False
    evidence = json.loads(kwargs["evidence"])
    sources = evidence["sources"]
    assert sources["founder_said"].startswith("We make running and training gear")
    assert "team sports" in sources["site_facts"] and sources["public_knowledge"] == ["Sells through its own stores and website"]
    assert sources["home_page_today"] == HOME_PAGE
    assert evidence["our_earlier_drafts"] == {"brand_strategy": {"company_category": "trail shoe retailer"}}
    # The business model was given as the category, so the category was asked for again.
    assert calls[1][1]["include_company_context"] is False
    assert saved[0]["company_category"] == "Everyday athletic gear brand"
    # Checked against the sources it was written from; what it is NOT is kept out of the check, as written.
    assert checked[0][1] == sources and "category_is_not" not in checked[0][0]
    assert saved[0]["category_is_not"] == STRATEGY["category_is_not"]


def test_a_small_company_gets_no_public_knowledge(monkeypatch):
    s, calls, saved, checked = strategist(monkeypatch, [{**STRATEGY, "company_category": "Running gear brand"}])
    s._set_brand_strategy({})
    assert "public_knowledge" not in json.loads(calls[0][1]["evidence"])["sources"]
    assert len(calls) == 1


def test_a_corrected_field_does_not_keep_the_bullet_it_was_listed_under(monkeypatch):
    from app.services.departments import marketing_setup
    monkeypatch.setattr(marketing_setup, "_claim_verdicts", lambda *a, **k: {"claims": [
        {"text": "- The premier store for every runner.", "verdict": "stronger_than_source",
         "kind": "soft", "rewrite": "- A store for runners."}]})
    out = marketing_setup.check_fields({"company_positioning": "The premier store for every runner."}, {})
    assert out == {"company_positioning": "A store for runners."}
