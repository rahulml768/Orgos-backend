"""Services firms must not be categorized as platforms; proof must match the site."""

from __future__ import annotations

from app.agents.marketing.brand_strategist import BrandStrategist


NUCLEO_LIKE = {
    "title": "Digital Marketing & Technology Company | Nucleo Analytics",
    "meta_description": "Driving Growth Through Digital Marketing & Technology",
    "summary": (
        "Nucleo Analytics helps businesses grow through strategic digital marketing, "
        "custom website development, mobile applications, AI-Powered solutions. "
        "Schedule a Free Consultation. 2400 + Happy Customers. Client Success Stories. "
        "Case Studies. What They Say About Our Company?"
    ),
}


def test_business_model_detects_services_agency():
    assert BrandStrategist._business_model_from_evidence(NUCLEO_LIKE) == "services"


def test_business_model_detects_product():
    own = {
        "summary": "Our SaaS platform dashboard. Sign up for a free trial. Pricing plans."
    }
    assert BrandStrategist._business_model_from_evidence(own) == "product"


def test_ground_rewrites_platform_category_for_agency():
    leaked = {
        "company_category": "Growth Acceleration Platform for SMBs",
        "company_positioning": (
            "We're not vendors; we're the single platform that unifies data."
        ),
        "messaging_hierarchy": {
            "primary_message": "The Growth Acceleration Platform that unifies marketing",
        },
        "elevator_pitch": "Our platform helps SMBs grow.",
        "taglines": ["One Platform. All Growth Levers."],
        "proof_strategy": {
            "allowed_social_proof": ["Founder story"],
            "not_allowed": ["Customer testimonials", "specific client counts"],
        },
    }
    fixed = BrandStrategist._ground_profile_to_evidence(leaked, NUCLEO_LIKE)
    assert "platform" not in fixed["company_category"].lower()
    assert "partner" in fixed["company_category"].lower() or "agency" in fixed[
        "company_category"].lower() or "growth" in fixed["company_category"].lower()
    assert "platform" not in fixed["company_positioning"].lower()
    assert "platform" not in fixed["messaging_hierarchy"]["primary_message"].lower()
    allowed = " ".join(fixed["proof_strategy"]["allowed_social_proof"]).lower()
    assert "testimonial" in allowed or "case stud" in allowed or "client" in allowed
    banned = " ".join(fixed["proof_strategy"]["not_allowed"]).lower()
    assert "testimonial" not in banned


def test_ground_respects_founder_platform_steer():
    leaked = {"company_category": "Growth Acceleration Platform for SMBs"}
    fixed = BrandStrategist._ground_profile_to_evidence(
        leaked, NUCLEO_LIKE,
        notes="We intend to own the growth acceleration platform category",
    )
    assert fixed["company_category"] == "Growth Acceleration Platform for SMBs"


AGENTRA_LIKE = {
    "title": "Agentra - AI employees for marketing, sales & reporting",
    "meta_description": (
        "AI employees for marketing, sales and reporting. They write your content, run SEO, "
        "reach prospects and report weekly, with your sign-off on what matters."
    ),
    "h2_sample": ["Don't build agents. Build organizations.", "Hire an organization, not a pile of bots."],
}


def test_a_product_that_does_seo_is_not_an_agency():
    assert BrandStrategist._business_model_from_evidence(AGENTRA_LIKE) != "services"
    with_nav = {**AGENTRA_LIKE, "summary": "Log in. Get started. Free during early access."}
    assert BrandStrategist._business_model_from_evidence(with_nav) == "product"


def test_a_product_keeps_its_own_category():
    fixed = BrandStrategist._ground_profile_to_evidence(
        {"company_category": "AI growth team platform for founders"}, AGENTRA_LIKE)
    assert fixed["company_category"] == "AI growth team platform for founders"


CANVAS_LIKE = {
    "company_name": "Canvas Client",
    "title": "Canvas Client — All-in-One Agency Work Management Platform",
    "meta_description": "Canvas Client brings everything your agency needs into one workspace - tasks, "
                        "projects, clients, communication and reports.",
    "summary": "Start free trial. Pricing plans from $24. Log in. Client portals for your clients.",
}


def test_a_product_for_agencies_is_not_an_agency():
    assert BrandStrategist._business_model_from_evidence(CANVAS_LIKE) == "product"
    fixed = BrandStrategist._ground_profile_to_evidence(
        {"company_category": "Agency work-management platform",
         "company_positioning": "The one platform an agency runs on."}, CANVAS_LIKE)
    assert fixed["company_category"] == "Agency work-management platform"
    assert "growth partner" not in fixed["company_positioning"].lower()
