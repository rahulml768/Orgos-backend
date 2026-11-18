"""A comparison must identify its own company from tenant data, not a namesake."""
from types import SimpleNamespace

import pytest

from app.agents.marketing.research_analyst import ResearchAnalyst
from app.agents.marketing.research_engine import InvestigationAngle, InvestigationPlan, ResearchEngine
from app.agents.marketing.research_identity import own_company_context, profile_text


COMPANY = {"id": "tenant-1", "name": "Agentra", "website": "https://www.agentra.live",
           "industry": "AI software", "description": "An AI organization OS with autonomous employees.",
           "knowledge": "Our AI employees work in Marketing and Sales. Prices and headquarters are not stated."}


def analyst(company=COMPANY):
    agent = ResearchAnalyst.__new__(ResearchAnalyst)
    agent.company_id = "tenant-1"
    calls, reads = [], []
    agent._agents = SimpleNamespace(get_company=lambda company_id: reads.append(company_id) or company)
    agent._run_and_publish = lambda report_type, intent, context: calls.append(
        (report_type, intent, context)) or ({"success": True}, {})
    return agent, calls, reads


@pytest.mark.parametrize("option", ["Agentra", " aGENTRA ", "agentra.live", "https://www.agentra.live/pricing"])
def test_own_option_uses_tenant_identity_and_site_knowledge(option):
    agent, calls, reads = analyst()
    result, action = agent._tool_compare_matrix({"title": "Agentra vs Lindy", "options": [option, "Lindy"],
                                                "criteria": ["product positioning"]})
    assert result["success"]
    assert reads == ["tenant-1"]
    context = calls[0][2]
    assert context["own_company"]["options"] == [option.strip()]
    assert context["own_company"]["domain"] == "agentra.live"
    assert context["own_company"]["knowledge"] == COMPANY["knowledge"]
    assert COMPANY["description"] in context["our_company"]
    assert "Paris" not in context["our_company"]


@pytest.mark.parametrize("option", ["Agentraly", "Agentra Labs", "agentra.live.evil", "agentra.ai"])
def test_partial_name_or_lookalike_domain_does_not_match_the_tenant(option):
    agent, calls, reads = analyst()
    agent._tool_compare_matrix({"title": "External options", "options": [option, "Lindy"],
                               "context": {"own_company": {"name": "spoofed tenant"}}})
    assert "own_company" not in calls[0][2]


def test_company_identity_outage_fails_comparison_instead_of_public_name_lookup():
    agent, calls, reads = analyst(None)
    result, action = agent._tool_compare_matrix({"title": "Own comparison", "options": ["Agentra", "Lindy"]})
    assert "Workspace identity" in result["error"]
    assert action["type"] == "error"
    assert not calls


def test_domain_alias_matches_short_company_name_when_it_is_on_the_tenant_site():
    identity = own_company_context({**COMPANY, "name": "Agentra"}, ["Agentra", "Lindy"])
    assert identity["options"] == ["Agentra"]


def comparison_plan(own, queries):
    return InvestigationPlan(title="Agentra vs Lindy", report_type="comparison_matrix",
                             angles=[InvestigationAngle(key="positioning", question="Product positioning", queries=queries)],
                             context={"options": ["Agentra", "Lindy"], "own_company": own,
                                      "our_company": profile_text(own)})


def test_own_company_queries_and_same_name_directory_hits_do_not_become_evidence():
    calls = []

    def search(query, opts):
        calls.append(query)
        return {"items": [{"title": "Agentra - Company Profile", "url": "https://directory.example/profile-d892",
                            "content": "Agentra is in Paris. Competitors include Edelman and Ogilvy."},
                           {"title": "Lindy product", "url": "https://lindy.ai/product",
                            "content": "Lindy supplies an AI assistant."}]}

    def no_prior_work(*a):
        raise AssertionError("A comparison's own identity must not come from old contaminated reports")

    engine = ResearchEngine("tenant-1", search_fn=search, memory_fn=no_prior_work, news_fn=no_prior_work)
    own = own_company_context(COMPANY, ["Agentra", "Lindy"])
    hits = engine._gather(comparison_plan(own, ["Agentra headquarters", "site:agentra.live pricing",
                                               "site:www.agentra.live products", "Lindy positioning"]),
                          "Compare Agentra vs Lindy")
    assert calls == ["Lindy positioning"]
    assert len(hits) == 2
    assert hits[0].source_type == "workspace"
    assert COMPANY["knowledge"] in hits[0].text
    assert hits[1].url == "https://lindy.ai/product"
    assert "Paris" not in "\n".join(hit.text for hit in hits)


def test_report_replaces_namesake_claims_with_stored_identity_and_keeps_requested_options(monkeypatch):
    own = own_company_context(COMPANY, ["Agentra", "Lindy"])
    plan = comparison_plan(own, [])
    engine = ResearchEngine("tenant-1", search_fn=lambda *a: {"items": []})
    monkeypatch.setattr(engine, "_plan", lambda *a: plan)
    monkeypatch.setattr(engine, "_synthesise", lambda *a: ({
        "title": plan.title, "criteria": ["positioning"],
        "rows": [{"option": "zAVORIK", "notes": "Headquartered in Paris", "pros": ["PR agency network"]},
                 {"option": "Ogilvy", "notes": "Directory competitor"}],
        "recommendation": "Choose Agentra because its Paris headquarters compete with Weber Shandwick.",
        "findings": [{"headline": "Agentra is headquartered in Paris", "sources": []},
                     {"headline": "Agentra competitors include Edelman and Ogilvy", "sources": []},
                     {"headline": "Headquarters are in Paris", "sources": []}],
    }, {}))
    result = engine.investigate("comparison_matrix", "Own comparison", plan.context)
    assert [row.option for row in result.report.rows] == ["Agentra", "Lindy"]
    ours = result.report.rows[0]
    # One line in the table; the stored profile itself is in our finding's detail, not pasted into a cell.
    assert COMPANY["description"] in ours.notes and COMPANY["knowledge"] not in ours.notes
    assert ours.pros == [] and ours.cons == []
    assert result.report.rows[1].evidence_strength.value == "low"
    dumped = result.report.model_dump_json()
    assert "Paris" not in dumped and "Edelman" not in dumped and "Ogilvy" not in dumped
    assert "Weber Shandwick" not in dumped
    assert "stored workspace profile" in result.report.recommendation
    assert result.report.findings[0].sources[0].source_type == "workspace"
    assert result.report.findings[0].sources[0].url is None
    assert COMPANY["knowledge"] in result.report.findings[0].detail


def test_missing_own_facts_stay_absent_instead_of_triggering_name_research(monkeypatch):
    own = own_company_context({"name": "Agentra", "domain": "agentra.live"}, ["Agentra", "Lindy"])
    engine = ResearchEngine("tenant-1", search_fn=lambda *a: (_ for _ in ()).throw(
        AssertionError("Own facts are not looked up by name")))
    plan = comparison_plan(own, ["Agentra headquarters and prices"])
    monkeypatch.setattr(engine, "_plan", lambda *a: plan)
    monkeypatch.setattr(engine, "_synthesise", lambda *a: ({"title": plan.title}, {}))
    report = engine.investigate("comparison_matrix", "Own comparison", plan.context).report
    assert "nothing about us is on file" in report.rows[0].notes
    assert "Paris" not in report.model_dump_json()
    # A finding that says nothing ("Company identity is on file.") was a founder's one headline.
    assert not any("Company identity is on file" in x.headline for x in report.findings)
