"""Research evidence must be gathered in FACTUAL search mode.

A dossier on Ahrefs came back citing only prior-work memory, with "0 sources cited",
because the engine used the default contextual mode. That mode is built for reading OUR
market: it appends our own profile terms to the query, restricts results to OUR
trusted_sources, and re-ranks by alignment with us. Pointed at an external subject all
three fight the search - ahrefs.com is not in our trusted sources, so Ahrefs' own pricing
page could never come back.
"""

import types

from app.agents.marketing.research_analyst import ResearchAnalyst
from app.agents.marketing.research_engine import InvestigationPlan, ResearchEngine

HIT = {"results": "1. Ahrefs Pricing\n   Source: https://ahrefs.com/pricing\n   $29/mo",
       "query_used": "q"}
EMPTY = {"results": "No relevant results found", "query_used": "q"}


def _engine(responses):
    """ResearchEngine whose search records the opts it was called with."""
    calls = []

    def search_fn(query, opts):
        calls.append(dict(opts))
        return responses(opts) if callable(responses) else responses

    return ResearchEngine("c1", search_fn=search_fn), calls


def test_plain_web_search_is_factual():
    engine, calls = _engine(HIT)
    plan = InvestigationPlan(title="t", report_type="research_brief", angles=[])
    engine._search_web("Ahrefs pricing 2026", plan)

    assert calls[0]["factual"] is True
    assert not calls[0].get("include_domains")


def test_competitor_official_pass_is_factual_and_whitelisted():
    engine, calls = _engine(HIT)
    plan = InvestigationPlan(title="t", report_type="competitor_dossier", angles=[],
                             context={"trusted_domains": ["ahrefs.com"]})
    engine._search_web_competitor("Ahrefs pricing", plan)

    assert calls[0]["factual"] is True
    assert calls[0]["include_domains"] == ["ahrefs.com"]


def test_fallback_after_an_empty_official_pass_is_still_factual():
    """The whitelisted pass finding nothing must not drop us back into contextual mode."""
    engine, calls = _engine(lambda opts: EMPTY if opts.get("include_domains") else HIT)
    plan = InvestigationPlan(title="t", report_type="competitor_dossier", angles=[],
                             context={"trusted_domains": ["ahrefs.com"]})
    hits = engine._search_web_competitor("Ahrefs pricing", plan)

    assert len(calls) == 2
    assert all(c["factual"] is True for c in calls)
    assert hits, "the unwhitelisted retry should still yield evidence"


def test_analyst_forwards_factual_to_contextual_search():
    """The flag has to survive the hop from the engine into ContextualSearch."""
    seen = {}

    stub = types.SimpleNamespace(
        company_id="c1",
        _search=types.SimpleNamespace(
            search=lambda cid, q, **kw: seen.update(kw) or HIT),
    )
    ResearchAnalyst._search_query(stub, "Ahrefs pricing", {"factual": True})
    assert seen.get("factual") is True

    seen.clear()
    ResearchAnalyst._search_query(stub, "our own traffic trend", {})
    assert "factual" not in seen, "contextual mode must stay the default elsewhere"
