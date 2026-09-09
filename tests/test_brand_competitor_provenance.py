"""A competitor in the brand profile must be one somebody actually researched.

Measured on live workspaces that signed up without naming rivals: brand profiles carrying
"XYZ Digital Agency" and "Agency A (pure SEO shop)" as literal competitors, plus real firms
the model recalled from training and we never crawled. Every writer positions against that
list, so an invented name reads as researched all the way down to a landing page.
"""

from __future__ import annotations

from app.agents.marketing.brand_strategist import BrandStrategist


def _agent() -> BrandStrategist:
    return BrandStrategist.__new__(BrandStrategist)


def _matrix(*names: str) -> list[dict]:
    return [{"competitor": n, "their_position": "p", "our_position": "q",
             "difference": "d"} for n in names]


def _names(rows: list) -> list[str]:
    return [r["competitor"] for r in rows]


def test_nothing_researched_keeps_no_competitors():
    kept = _agent()._verified_competitors(
        _matrix("XYZ Digital Agency", "ABC Tech Solutions"), [], {})
    assert kept == []


def test_model_recalled_names_are_dropped_alongside_researched_ones():
    """The dangerous case: real companies, never crawled - they look researched."""
    kept = _agent()._verified_competitors(
        _matrix("Mindra", "WebFX", "Cleveroad"), ["Mindra"], {})
    assert _names(kept) == ["Mindra"]


def test_previous_run_analysis_counts_as_provenance():
    kept = _agent()._verified_competitors(
        _matrix("Overvue.ai"), [], {"meta": {"competitors_analysed": ["overvue.ai"]}})
    assert _names(kept) == ["Overvue.ai"]


def test_a_name_matches_its_own_domain_either_way_round():
    """'Mindra' and 'mindra.co' are one competitor - dropping it would lose real work."""
    assert _names(_agent()._verified_competitors(_matrix("Mindra"), ["mindra.co"], {})) == ["Mindra"]
    assert _names(_agent()._verified_competitors(
        _matrix("https://www.Overvue.ai/"), ["overvue.ai"], {})) == ["https://www.Overvue.ai/"]


def test_our_own_site_is_never_kept_as_a_competitor():
    """Live: zavorik.com was crawled as a rival and the founder got Zavorik vs Zavorik.com."""
    agent = _agent()
    agent._brand_site_url = lambda: "https://zavorik.com"
    agent._company_name = lambda: "Zavorik AI"
    kept = agent._verified_competitors(
        _matrix("Zavorik.com", "Mindra"), ["zavorik.com", "Mindra"], {})
    assert _names(kept) == ["Mindra"]


def test_own_domain_is_stripped_before_it_is_crawled():
    agent = _agent()
    agent._brand_site_url = lambda: "https://www.zavorik.com"
    agent._company_name = lambda: "Zavorik AI"
    assert agent._strip_own_company(["zavorik.com", "Mindra", "Zavorik AI"]) == ["Mindra"]


def test_empty_and_malformed_matrices_are_safe():
    agent = _agent()
    assert agent._verified_competitors(None, ["Mindra"], {}) == []
    assert agent._verified_competitors([], ["Mindra"], {}) == []
    assert agent._verified_competitors(["not a dict", {}], ["Mindra"], {}) == []


def test_an_empty_matrix_is_explained_rather_than_left_looking_unfinished():
    """Measured: the strategy came back with no comparison and the founder was told to run
    the strategist again - which produces the same empty matrix, because the missing input
    was never a second run, it was a name."""
    import inspect

    src = inspect.getsource(BrandStrategist._set_brand_strategy)
    assert "NO competitor matrix" in src
    assert "Do NOT suggest re-running this" in src


def test_prompt_forbids_naming_competitors_when_none_were_crawled():
    """The instruction and the filter have to agree - otherwise the model spends its
    output on a matrix that is then thrown away."""
    import inspect

    src = inspect.getsource(BrandStrategist._set_brand_strategy)
    assert "competitor_instruction" in src
    assert 'Return \\"competitor_matrix\\": []' in src
    assert "Never list our own company name" in src
    assert "cast the AI assistant" in src
