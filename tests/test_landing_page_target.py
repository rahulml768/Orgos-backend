"""Landing pages must follow the user-named target site, not the Orgos account profile."""

from app.services.landing_page_target import (
    derive_brand_name,
    extract_url_from_text,
    format_target_evidence,
    hosts_match,
    normalize_website_url,
    resolve_target_website,
)


def test_normalize_website_url_adds_scheme():
    assert normalize_website_url("agentra.live") == "https://agentra.live"


def test_extract_url_from_text():
    assert extract_url_from_text("page for https://agentra.live please") == "https://agentra.live"
    assert extract_url_from_text("build for agentra.live") == "https://agentra.live"


def test_hosts_match():
    assert hosts_match("https://agentra.live", "agentra.live")
    assert not hosts_match("https://agentra.live", "https://zavorik.com")


def test_derive_brand_name_from_title():
    assert derive_brand_name("Agentra Live - AI Agents", "https://agentra.live") == "Agentra Live"


def test_derive_brand_name_from_domain():
    assert derive_brand_name(None, "https://agentra.live") == "Agentra"


def test_resolve_target_prefers_explicit():
    url = resolve_target_website(
        explicit="https://agentra.live",
        task="landing page for zavorik.com",
        company_website="https://zavorik.com",
    )
    assert url == "https://agentra.live"


def test_resolve_target_from_task_when_different_from_profile():
    url = resolve_target_website(
        explicit="",
        task="i want a landing page for https://agentra.live",
        company_website="https://zavorik.com",
    )
    assert url == "https://agentra.live"


def test_format_target_evidence_names_target_brand():
    block = format_target_evidence({
        "url": "https://agentra.live",
        "brand_name": "Agentra",
        "site_content": "Deploy AI agents in minutes.",
    })
    assert "Agentra" in block
    assert "agentra.live" in block
    assert "Deploy AI agents" in block


def test_landing_page_render_spec_uses_target_brand():
    from app.agents.marketing.demand_gen_specialist import DemandGenSpecialist

    agent = DemandGenSpecialist.__new__(DemandGenSpecialist)
    agent.company_id = "test-co"
    spec = agent._landing_page_render_spec(
        {
            "headline": "Try Agentra free",
            "subhead": "14-day trial",
            "sections": [],
            "cta": "Start trial",
        },
        "Free trial",
        target_ctx={
            "url": "https://agentra.live",
            "brand_name": "Agentra",
            "visuals": {"accent": "#00AA55", "font_family": "Inter", "dark": False},
        },
    )
    assert spec["company_name"] == "Agentra"
    assert spec["accent"] == "#00AA55"
    assert spec["font_family"] == "Inter"


def test_professional_renderer_outputs_full_page_structure():
    from app.services.landing_page_renderer import render_landing_page_html

    html = render_landing_page_html({
        "company_name": "Agentra",
        "eyebrow": "AI operations platform",
        "headline": "Put an AI team to work",
        "subheadline": "A grounded description of the offer.",
        "primary_cta": "Start a trial",
        "secondary_cta": "See how it works",
        "meta_description": "Agentra landing page",
        "sections": [
            {
                "kind": "problem",
                "eyebrow": "The challenge",
                "heading": "Work stalls between teams",
                "body": "Explain the problem without invented metrics.",
                "bullets": ["A concrete point", "Another grounded point"],
            },
            {
                "kind": "how_it_works",
                "eyebrow": "How it works",
                "heading": "From request to completed work",
                "body": "Explain the workflow.",
                "bullets": ["Request", "Review", "Complete"],
            },
            {
                "kind": "use_cases",
                "eyebrow": "Use cases",
                "heading": "Built around real team workflows",
                "body": "Describe supported use cases.",
                "bullets": ["Marketing", "Sales"],
            },
        ],
        "objections": [{"objection": "Can I stay in control?", "answer": "Yes."}],
        "final_cta": {
            "heading": "Ready to see Agentra in action?",
            "body": "Start with one workflow.",
            "cta": "Start a trial",
        },
        "form_heading": "Start your trial",
        "form_subhead": "Tell us where to reach you.",
        "form": {
            "company_id": "test-co",
            "submit_label": "Start a trial",
            "fields": [{"name": "email", "label": "Work email", "type": "email", "required": True}],
        },
        "accent": "#00AA55",
        "font_family": "Inter",
    })

    assert '<meta name="description" content="Agentra landing page"/>' in html
    assert "See how it works" in html
    assert "content-section" in html
    assert "From request to completed work" in html
    assert "Ready to see Agentra in action?" in html
    assert "Start your trial" in html
    assert "utm_" in html
    assert "data.utm = utm" in html
    assert "Zavorik" not in html
