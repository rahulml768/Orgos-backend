"""Regressions from the campaign/research/content audit; no live tools or writes."""
from unittest.mock import AsyncMock, Mock

import pytest

from app.agents.marketing.campaign_manager import CampaignManager
from app.agents.marketing.content_writer import ContentWriter
from app.agents.marketing.research_engine import EvidenceHit, InvestigationPlan, ResearchEngine
from app.agents.marketing.research_provenance import bind_sources
from app.agents.marketing.schemas import parse_report


def manager():
    agent = object.__new__(CampaignManager)
    agent.company_id = "company"
    agent.node = {"name": "Parker", "department_id": "marketing"}
    agent._past_performance = Mock(return_value=[])
    agent._publish = Mock(return_value=None)
    agent._campaigns = Mock()
    return agent


@pytest.mark.parametrize("amounts", [[800, 800], [1000, -1], [float("nan"), 100], [float("inf"), 0]])
def test_invalid_split_is_not_published(amounts):
    agent = manager()
    agent.llm_json = Mock(return_value={"allocations": [
        {"channel": "google", "amount": amounts[0]}, {"channel": "meta", "amount": amounts[1]}]})
    result, _ = agent._allocate_budget({"total_budget": "1000"})
    assert result.get("error")
    agent._publish.assert_not_called()


@pytest.mark.parametrize("total", ["0", "-1", "NaN", "Infinity", True])
def test_invalid_total_never_reaches_model(total):
    agent = manager()
    agent.llm_json = Mock()
    assert agent._allocate_budget({"total_budget": total})[0].get("error")
    agent.llm_json.assert_not_called()


def test_percentages_are_derived_from_validated_amounts():
    agent = manager()
    agent.llm_json = Mock(return_value={"allocations": [
        {"channel": "google", "amount": 700, "pct": 1},
        {"channel": "meta", "amount": 300, "pct": 99}]})
    result, _ = agent._allocate_budget({"total_budget": "1000", "channels": ["google", "meta"]})
    assert [a["pct"] for a in result["allocation"]["allocations"]] == [70, 30]


@pytest.mark.parametrize("total,currency", [("INR 1000", "INR"), ("1000", None)])
def test_allocation_cannot_invent_a_currency(total, currency):
    agent = manager()
    agent.llm_json = Mock(return_value={"currency": "USD", "allocations": [{"channel": "google", "amount": 1000}]})
    result, _ = agent._allocate_budget({"total_budget": total})
    assert result["allocation"]["currency"] == currency


def test_parker_uses_shared_launch_and_does_not_create_active_campaign(monkeypatch):
    agent = manager()
    launch = Mock(return_value=({"status": "pending_approval"}, {}))
    monkeypatch.setattr("app.services.ads_launch.launch_ads_campaign", launch)
    args = {"platform": "google_ads", "budget": "INR 2000 daily", "landing_url": "https://example.com",
            "ad_groups": [{"name": "hair"}], "guardrails": {"max_daily_spend": 2000}}
    assert agent._launch_campaign(args)[0]["status"] == "pending_approval"
    assert launch.call_args.kwargs["args"] == args
    agent._campaigns.create.assert_not_called()
    schema = next(t["function"]["parameters"]["properties"] for t in agent._extra_tools()
                  if t["function"]["name"] == "launch_campaign")
    assert {"ad_groups", "sitelinks", "callouts", "budget_currency", "budget_period"} <= schema.keys()


def test_approved_google_campaign_keeps_guardrails_and_paused_state(monkeypatch):
    from app.services.analytics.google_ads_api_service import GoogleAdsApiService
    from app.services.workflow.approval_service import ApprovalService
    from app.repositories.campaign_repository import CampaignRepository
    monkeypatch.setattr(GoogleAdsApiService, "account_currency", AsyncMock(return_value="INR"))
    monkeypatch.setattr(GoogleAdsApiService, "preflight", AsyncMock(return_value={"ready": True, "errors": []}))
    monkeypatch.setattr(GoogleAdsApiService, "create_search_campaign", AsyncMock(return_value={
        "success": True, "campaign_id": "42", "campaign_name": "Launch", "status": "PAUSED"}))
    monkeypatch.setattr(CampaignRepository, "find_by_name", Mock(return_value=None))
    create = Mock(return_value={"id": "local"})
    monkeypatch.setattr(CampaignRepository, "create", create)
    rails = {"max_daily_spend": 2000}
    result = ApprovalService()._execute_google_ads_create({
        "company_id": "company", "objective": "Leads", "budget": 2000,
        "budget_currency": "INR", "budget_period": "daily", "guardrails": rails,
        "landing_url": "https://example.com", "department_id": "marketing",
        "keywords": ["care"], "headlines": ["Care", "Shop Care", "Try Care"],
        "descriptions": ["Discover care.", "Explore care products."],
    })
    assert result["status"] == "created"
    assert create.call_args.kwargs["guardrails"] == rails
    assert create.call_args.kwargs["status"] == "paused"


def hit(url="https://example.com/pricing", source_type="web"):
    return EvidenceHit(angle_key="pricing", query="pricing", source_type=source_type,
                       text="The plan costs 20 per month.", url=url, title="Pricing")


def test_empty_research_cannot_cite_fabricated_sources():
    engine = ResearchEngine("company", search_fn=lambda *a: {})
    data = {"findings": [{"headline": "Made up pricing", "confidence": "high",
                         "sources": [{"url": "https://invented.invalid", "origin": "official"}]}]}
    plan = InvestigationPlan(title="Pricing", report_type="research_brief", angles=[])
    report = parse_report("research_brief", engine._enrich_structured("research_brief", data, plan, []))
    assert all(f.confidence.value == "low" and not f.sources for f in report.findings)
    assert "Made up pricing" not in report.model_dump_json()


def test_citations_must_match_exact_retrieved_page_and_quotes():
    data = {"findings": [
        {"headline": "Unknown", "confidence": "high", "sources": [{"url": "https://example.com/other"}]},
        {"headline": "Pricing", "sources": [{"url": "https://example.com/pricing#plans",
         "origin": "official", "excerpt": "Invented quote"}]}]}
    report = bind_sources(data, [hit()])
    assert report["findings"][0]["confidence"] == "low"
    assert not report["findings"][0]["sources"]
    source = report["findings"][1]["sources"][0]
    assert source["origin"] == "third_party" and source["excerpt"] == ""


def test_valid_official_evidence_survives():
    data = {"findings": [{"headline": "Pricing", "confidence": "high", "sources": [
        {"url": "https://example.com/pricing", "excerpt": "20 per month"}]}]}
    report = bind_sources(data, [hit(source_type="web_official")])
    assert report["findings"][0]["confidence"] == "high"
    assert report["findings"][0]["sources"][0]["origin"] == "official"
    assert report["findings"][0]["sources"][0]["excerpt"] == "20 per month"


@pytest.mark.parametrize("sources", [[], [{"url": "https://invented.invalid"}]])
def test_claim_verdict_without_matching_evidence_is_not_safe_to_cite(sources):
    data = {"claim": "Claim", "verdict": "supported", "safe_to_cite": True, "supporting_evidence": sources}
    report = parse_report("claim_verdict", bind_sources(data, [hit()]))
    assert not report.safe_to_cite and report.verdict.value == "inconclusive"


def writer():
    agent = object.__new__(ContentWriter)
    agent._publish_table = Mock()
    agent._auto_save = Mock()
    agent._humanize_items = lambda values, **kw: values
    return agent


def test_repurpose_preserves_source_ending():
    agent = writer()
    source = "A" * 9000 + " ENDING_CTA https://example.com/signup"
    agent._llm_json_ctx = Mock(return_value={"repurposed": [{"format": "email", "content": "Copy"}]})
    agent._repurpose_content({"source_content": source, "target_formats": ["email"]})
    assert source in agent._llm_json_ctx.call_args.args[0]


@pytest.mark.parametrize("field", ["cta_url", "cta_url_placeholder"])
def test_email_url_survives_export_and_handoff(field):
    agent = writer()
    agent._llm_json_ctx = Mock(return_value={"emails": [{"subject_line": "Hello", "body": "Copy",
                                                        field: "https://example.com/signup"}]})
    result, _ = agent._write_email_sequence({"purpose": "welcome"})
    _, columns, rows = agent._publish_table.call_args.args
    assert rows[0][columns.index("cta_url")] == "https://example.com/signup"
    assert result["emails"][0][field] == "https://example.com/signup"


def test_blog_placeholder_warning_survives_final_instruction(monkeypatch):
    monkeypatch.setenv("CONTENT_PIPELINE", "full")     # the multi-pass gate's own path
    agent = writer()
    agent._task = "Write a blog"
    agent._search_web = Mock(return_value="")
    agent._serp_structure = Mock(return_value={})
    agent._guidance_block = Mock(return_value="")
    agent._target_words = Mock(return_value=1000)
    agent._grounded_context = Mock(return_value="")
    agent._blog_outline = Mock(return_value={"title": "Article"})
    agent._draft_article = Mock(return_value="Draft")
    agent._humanize_publish = Mock(return_value={
        "final": "A [PLACEHOLDER - needs a real figure] marker.",
        "ai_score_before": 0, "ai_score_after": 0, "grammar_issues_fixed": 0,
        "humanise_rounds": 0, "passed": True, "placeholders": 1,
        "word_count": 10, "word_count_target": 1000, "word_count_met": False,
    })
    result, _ = agent._write_blog_post({"topic": "Article"})
    assert "PLACEHOLDER" in result["instruction"]
    assert "real figure must go in before publishing" in result["instruction"]
    assert "EXACTLY 10 words" in result["instruction"]


def test_creative_brief_is_assigned_to_copy_and_design_specialists(monkeypatch):
    agent = manager()
    agent.llm_json = Mock(return_value={"message": "Product launch", "tone": "direct"})
    save = Mock(return_value={"assignments": [{"task_id": "copy"}, {"task_id": "design"}], "errors": []})
    monkeypatch.setattr("app.services.campaign_work.campaign_roster", Mock(return_value=[]))
    monkeypatch.setattr("app.services.campaign_work.save_campaign_work", save)
    result, _ = agent._coordinate_creative({"campaign": "Launch", "assets": ["email copy", "banner image"]})
    assert result["success"] and len(result["assignments"]) == 2
    slots = save.call_args.args[3]
    assert [s["owner"] for s in slots] == ["content_writer", "creative_designer"]
    assert all(s["brief"]["message"] == "Product launch" for s in slots)


def test_calendar_does_not_claim_failed_assignments_were_saved(monkeypatch):
    agent = manager()
    agent.llm_json = Mock(return_value={"weeks": [{"week": 1, "owner": "content_writer", "activity": "Email"}]})
    monkeypatch.setattr("app.services.campaign_work.campaign_roster", Mock(return_value=[]))
    monkeypatch.setattr("app.services.campaign_work.save_campaign_work", Mock(return_value={
        "assignments": [], "errors": [{"error": "Owner missing"}]}))
    result, _ = agent._build_calendar({"campaign": "Launch", "weeks": 2})
    assert not result["success"] and result["errors"]
    assert result["weeks"] == 2 and result["activities"] == 1


def test_campaign_tasks_are_assigned_linked_and_reused(monkeypatch):
    from app.services import campaign_work
    tasks, items = [], []
    task_repo = Mock()
    task_repo.find_many.side_effect = lambda **kw: [t for t in tasks if all(t.get(k) == v for k, v in kw.items())]
    def create(company_id, data):
        row = {"id": "task-1", "company_id": company_id, **data}
        tasks.append(row)
        return row
    task_repo.create.side_effect = create
    def update(task_id, company_id, data):
        tasks[0].update(data)
        return tasks[0]
    task_repo.update.side_effect = update
    calendar = Mock()
    calendar._repo.find_many.side_effect = lambda **kw: items[:]
    def create_item(company_id, data):
        row = {"id": "calendar-1", **data}
        items.append(row)
        return row
    calendar.create_item.side_effect = create_item
    def update_item(company_id, item_id, data):
        items[0].update(data)
        return items[0]
    calendar.update_item.side_effect = update_item
    monkeypatch.setattr(campaign_work, "TaskRepository", lambda: task_repo)
    monkeypatch.setattr(campaign_work, "CalendarService", lambda: calendar)
    args = ("company", "marketing", "Launch", [{"owner": "content_writer", "activity": "Email", "week": 2}])
    kw = {"roster": [{"role": "content_writer", "name": "Blake"}], "author": "Parker"}
    for _ in range(2):
        result = campaign_work.save_campaign_work(*args, **kw)
        assert not result["errors"]
    assert len(tasks) == len(items) == 1
    assert tasks[0]["assigned_to"] == "Blake" and tasks[0]["status"] == "pending"
    assert items[0]["task_id"] == "task-1"
    assert items[0]["content_type"] == "campaign" and items[0]["status"] == "draft"
    args[3][0]["brief"] = {"message": "Revised copy brief"}
    assert not campaign_work.save_campaign_work(*args, **kw)["errors"]
    assert "Revised copy brief" in tasks[0]["description"]
    assert items[0]["body"] == tasks[0]["description"]
    assert len(tasks) == len(items) == 1
    # Calendar failure preserves the saved task ID and can be retried without a new task.
    items.clear()
    calendar.create_item.side_effect = ValueError("database unavailable")
    failed = campaign_work.save_campaign_work(*args, **kw)
    assert failed["errors"][0]["task_id"] == "task-1"
    assert len(tasks) == 1


def test_missing_specialist_is_reported_without_inventing_assignment(monkeypatch):
    from app.services import campaign_work
    repo = Mock()
    monkeypatch.setattr(campaign_work, "TaskRepository", lambda: repo)
    monkeypatch.setattr(campaign_work, "CalendarService", Mock())
    result = campaign_work.save_campaign_work("company", "marketing", "Launch",
        [{"activity": "Copy", "owner": "invented"}], roster=[], author="Parker")
    assert result["errors"] and not result["assignments"]
    repo.create.assert_not_called()
