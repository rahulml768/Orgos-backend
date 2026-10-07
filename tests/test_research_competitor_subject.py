"""A rival's factual dossier must not inherit our company's brand instructions."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.agents.marketing.research_analyst import ResearchAnalyst
from app.agents.marketing.research_engine import EvidenceHit, InvestigationPlan, ResearchEngine


OUR_FACTS = "name: Zavorik\ndescription: OUR_PRIVATE_CATEGORY_FOR_MARKETING"


def dossier_plan():
    return InvestigationPlan(title="Lindy Competitor Dossier", report_type="competitor_dossier",
                             angles=[], context={"competitor": "Lindy", "our_company": OUR_FACTS})


def engine_and_prompts(monkeypatch):
    engine = ResearchEngine("tenant-1", search_fn=lambda *a: {})
    prompts = []
    monkeypatch.setattr(engine, "_llm_json", lambda prompt, **kwargs: prompts.append(prompt) or {})
    return engine, prompts


def test_factual_planner_keeps_subject_and_focus_without_own_positioning(monkeypatch):
    engine, prompts = engine_and_prompts(monkeypatch)
    context = {**dossier_plan().context, "focus": "pricing and integration coverage"}

    plan = engine._plan("competitor_dossier", "Competitor dossier: Lindy", context)

    assert "Lindy" in prompts[0] and "pricing and integration coverage" in prompts[0]
    assert "OUR_PRIVATE_CATEGORY_FOR_MARKETING" not in prompts[0]
    assert plan.context["our_company"] == OUR_FACTS  # comparison can use it later


def test_factual_chunk_receives_competitor_evidence_without_own_positioning(monkeypatch):
    engine, prompts = engine_and_prompts(monkeypatch)
    evidence = [EvidenceHit(angle_key="positioning", query="Lindy positioning",
                            source_type="web_official", text="Lindy is an AI teammate.",
                            url="https://www.lindy.ai/", title="Lindy homepage")]

    engine._synthesise(dossier_plan(), evidence, ["competitor", "positioning", "pricing_signals"])

    assert "SUBJECT: Lindy" in prompts[0]
    assert "Lindy is an AI teammate." in prompts[0]
    assert "OUR_PRIVATE_CATEGORY_FOR_MARKETING" not in prompts[0]


@pytest.mark.parametrize("chunk", [False, True])
def test_comparison_judgement_retains_own_facts_with_explicit_claim_limits(monkeypatch, chunk):
    engine, prompts = engine_and_prompts(monkeypatch)
    if chunk:
        engine._synthesise(dossier_plan(), [], ["comparison", "key_takeaways"])
    else:
        engine._synthesise_judgement(dossier_plan(), {"positioning": [{"headline": "AI teammate"}]})

    assert OUR_FACTS in prompts[0]
    if not chunk:
        assert "must be explicitly present in the stored facts" in prompts[0]
        assert "unknown, not a weakness" in prompts[0]


def test_dossier_uses_neutral_tenant_facts_instead_of_writer_brand_rules(monkeypatch):
    agent = ResearchAnalyst.__new__(ResearchAnalyst)
    agent.company_id = "tenant-1"
    company = {"name": "Zavorik", "description": "OUR_PRIVATE_CATEGORY_FOR_MARKETING",
               "knowledge": "Prices and security certification are not stated."}
    agent._agents = SimpleNamespace(get_company=Mock(return_value=company))
    agent._brand_profile_block = Mock(side_effect=AssertionError("Writer imperatives are not research facts"))
    agent._search = object()
    agent._run_and_publish = Mock(return_value=({"success": True}, {}))
    monkeypatch.setattr("app.agents.marketing.research_analyst.CompetitorDomainResolver",
                        lambda *a: SimpleNamespace(resolve=lambda *a: SimpleNamespace(domains=[])))

    agent._tool_competitor_dossier({"competitor": "Lindy", "context": {"our_company": "spoofed"}})

    context = agent._run_and_publish.call_args.args[2]
    assert context["competitor"] == "Lindy"
    assert "name: Zavorik" in context["our_company"]
    assert company["knowledge"] in context["our_company"]
    assert "spoofed" not in context["our_company"]
    agent._brand_profile_block.assert_not_called()


def test_unavailable_own_profile_keeps_competitor_research_and_drops_untrusted_own_context(monkeypatch):
    agent = ResearchAnalyst.__new__(ResearchAnalyst)
    agent.company_id = "tenant-1"
    agent._agents = SimpleNamespace(get_company=Mock(side_effect=RuntimeError("profile unavailable")))
    agent._search = object()
    agent._run_and_publish = Mock(return_value=({"success": True}, {}))
    monkeypatch.setattr("app.agents.marketing.research_analyst.CompetitorDomainResolver",
                        lambda *a: SimpleNamespace(resolve=lambda *a: SimpleNamespace(domains=[])))

    agent._tool_competitor_dossier({"competitor": "Lindy", "context": {"our_company": "invented enterprise brand"}})

    assert "our_company" not in agent._run_and_publish.call_args.args[2]
    assert agent._run_and_publish.call_args.args[0] == "competitor_dossier"
