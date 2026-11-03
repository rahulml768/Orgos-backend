"""Social IG quality: product-faithful visuals + no 'report' framing for posts."""

from __future__ import annotations

from app.agents.base import EmployeeAgent
from app.agents.marketing.creative_designer import CreativeDesigner
from app.agents.marketing.content_writer import ContentWriter


def test_social_graphic_prompt_grounds_product_not_payments():
    """Jordan without company grounding invented 'Simplify Your Payments with Agentra'."""
    d = CreativeDesigner.__new__(CreativeDesigner)
    d._company_profile_line = lambda: (  # type: ignore[method-assign]
        "OUR COMPANY - Agentra · AI Department-as-a-Service for SMB teams"
    )
    d._brand_prompt_suffix = lambda: ""  # type: ignore[method-assign]
    d._company_name = lambda: "Agentra"  # type: ignore[method-assign]

    prompt = d._product_grounded_prompt("Instagram post about what we do")
    assert "AI Department-as-a-Service" in prompt
    assert "Brand lock" in prompt or "advertise ONLY" in prompt
    assert "payments" in prompt.lower()  # forbidden category named so the model avoids it
    assert "Prefer NO slogan" in prompt or "company name" in prompt


def test_social_graphic_uses_exact_overlay_only_when_given():
    d = CreativeDesigner.__new__(CreativeDesigner)
    d._company_profile_line = lambda: "OUR COMPANY - Agentra"  # type: ignore[method-assign]
    d._brand_prompt_suffix = lambda: ""  # type: ignore[method-assign]
    d._company_name = lambda: "Agentra"  # type: ignore[method-assign]

    prompt = d._product_grounded_prompt(
        "team collage", text_overlay="पूरी AI टीम, एक सब्सक्रिप्शन में",
    )
    assert "पूरी AI टीम" in prompt
    assert "ONLY this exact on-image text" in prompt


def test_report_handback_skips_social_posts_table():
    """Blake's social-posts xlsx must not become 'Your report is ready'."""
    agent = EmployeeAgent.__new__(EmployeeAgent)
    dels = [
        {
            "to": "content_writer",
            "artifacts": [{
                "title": "Social posts - Agentra क्या करता है",
                "report_type": "table",
                "summary_points": ["Instagram - 1. Agentra क्या करता है?"],
            }],
        },
        {
            "to": "creative_designer",
            "artifacts": [],
            "assets": [{"id": "asset-1"}],
        },
    ]
    assert agent._deterministic_report_handback(dels) is None


def test_report_handback_still_lists_real_research_reports():
    agent = EmployeeAgent.__new__(EmployeeAgent)
    dels = [
        {
            "to": "research_analyst",
            "artifacts": [{
                "title": "Competitor dossier - Acme",
                "report_type": "competitor_dossier",
                "summary_points": ["Acme raised Series B"],
                "summary_stats": [],
            }],
        },
        {
            "to": "seo_specialist",
            "artifacts": [{
                "title": "SEO audit - example.com",
                "report_type": "report",
                "summary_points": ["Title tags missing on 12 pages"],
                "summary_stats": [{"label": "Score", "value": "62"}],
            }],
        },
    ]
    out = agent._deterministic_report_handback(dels)
    assert out is not None
    assert "Your reports are ready" in out
    assert "Competitor dossier" in out
    assert "SEO audit" in out


def test_write_social_posts_detects_hindi_and_hinglish_separately():
    import inspect
    body = inspect.getsource(ContentWriter._write_social_posts)
    assert "publish_register" in body
    # The rules themselves live in _social_language_rules - checked by what they say.
    hinglish = ContentWriter._social_language_rules("hinglish", "", "topic")
    hindi = ContentWriter._social_language_rules("hi", "", "topic")
    assert "Hinglish" in hinglish and "Devanagari" in hindi and hinglish != hindi
