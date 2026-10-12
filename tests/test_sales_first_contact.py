from unittest.mock import MagicMock

import pytest

from app.agents.sales.outreach_specialist import OutreachSpecialist
from app.services.outreach.prospect_identity import check_buyer_site


@pytest.mark.parametrize("matches,ids,confirmed", [
    (True, [0], True), (True, [99], False), (False, [0], False),
    (True, [], False), (True, [True], False), (True, "0", False),
])
def test_identity_requires_grounded_buyer_evidence(monkeypatch, matches, ids, confirmed):
    monkeypatch.setattr("app.services.outreach.prospect_identity.read_page", lambda u: {
        "url": u, "text": "Acme. Cloud software for growing business teams. Contact our sales team."})
    result = check_buyer_site("Acme", "acme.com", "B2B SaaS companies", ask=lambda *a: {
        "matches_segment": matches, "evidence_ids": ids})
    assert result["confirmed"] is confirmed
    if confirmed:
        assert result["evidence"] == "Acme. Cloud software for growing business teams. Contact our sales team."


def test_unreadable_or_missing_identity_cannot_reach_outreach(monkeypatch):
    monkeypatch.setattr("app.services.outreach.prospect_identity.read_page", lambda u: None)
    assert not check_buyer_site("Acme", "", "B2B SaaS")["confirmed"]
    assert not check_buyer_site("Acme", "acme.com", "B2B SaaS")["confirmed"]


def writer(results):
    agent = OutreachSpecialist.__new__(OutreachSpecialist)
    agent._llm_json_ctx = MagicMock(side_effect=lambda prompt, *args, **kwargs:
        {"unsupported": []} if prompt.startswith("Check recipient facts") else
        {"subject": "A question", "body": "Hello team,\nWould a conversation be relevant?\nRahul\nReply no thanks and I will stop."})
    agent._send_outreach_email = MagicMock(side_effect=[(r, {}) for r in results])
    return agent


def deliver(agent):
    return agent.deliver_first_contact({"id": "lead", "email": "hello@acme.com"},
        {"description": "Our actual product"}, "Their actual product", "Rahul")


def test_first_contact_rewrites_only_a_copy_refusal():
    agent = writer([{"error": "Rewrite these unsupported product claims before sending: sync"},
                    {"sent": True, "message_id": "gmail-receipt"}])
    assert deliver(agent)["sent"]
    assert agent._send_outreach_email.call_count == 2
    drafts = [c for c in agent._llm_json_ctx.call_args_list if c.args[0].startswith("Write one")]
    assert "sync" in drafts[-1].args[0]
    assert agent._send_outreach_email.call_args.args[0]["lead_id"] == "lead"


@pytest.mark.parametrize("result", [{"error": "Provider timed out; outcome ambiguous"},
    {"error": "Delivery already claimed"}, {"error": "Do not contact"}, {"sent": True}])
def test_first_contact_does_not_retry_a_delivery_outcome(result):
    agent = writer([result])
    assert deliver(agent) == result
    assert agent._send_outreach_email.call_count == 1


def test_copy_rewrites_are_bounded():
    error = {"error": "Rewrite these unsupported product claims before sending: sync"}
    agent = writer([error]*3)
    assert deliver(agent) == error
    assert agent._send_outreach_email.call_count == 3


def test_background_first_contact_calls_employee_delivery_and_counts_receipt(monkeypatch):
    from app.services.departments.loop import DepartmentLoop
    from app.services.departments.charters import SALES
    team = [{"role": "sales_development_rep", "name": "Jordan"},
            {"role": "outreach_specialist", "name": "Casey"}]
    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository.get_by_department",
                        lambda *a: team)
    monkeypatch.setattr("app.services.company.initiative_runner.InitiativeRunner._approvals_since",
                        lambda *a: [])
    receipt = {"type": "outreach_email", "status": "sent", "payload": {"lead_id": "lead",
               "execution_result": {"status": "sent", "message_id": "provider-id"}}}
    monkeypatch.setattr("app.services.outreach.sales_delivery_service.delivery_receipts", lambda *a, **kw: [receipt])
    monkeypatch.setattr(DepartmentLoop, "_research", lambda *a: "Actual account research")
    monkeypatch.setattr(DepartmentLoop, "_sender", lambda *a: "Rahul")
    agent = MagicMock()
    agent.deliver_first_contact.return_value = {"sent": True}
    monkeypatch.setattr("app.agents.registry.agent_for", lambda *a: agent)
    lead = {"id": "lead", "company": "Buyer", "email": "hello@buyer.com"}
    result = DepartmentLoop()._play({"id": "co", "guardrails": {"sales_delivery": {"enabled": True}}},
        {"id": "dept", "name": "Sales"}, SALES, [lead], ["lead"], "Director selected buyer",
        "First email", email="first email")
    agent.deliver_first_contact.assert_called_once()
    assert result["status"] == "done" and not result["missing"] and result["approvals"] == [receipt]


def test_wrong_buyer_identity_is_deferred_before_contact_or_email_job(monkeypatch):
    from datetime import datetime, timezone
    from app.services.departments.weekly import WeeklyReview
    from app.services.departments.charters import SALES
    lead = {"id": "wrong", "company_name": "Outshine", "target_domain": "outshineofficial.com",
            "status": "researched", "qualification": {"original_evidence": "preserved"}}
    repo = MagicMock()
    repo.list_for_company.return_value = [lead]
    repo.update.side_effect = lambda lid, cid, data: {**lead, **data}
    monkeypatch.setattr("app.repositories.lead_repository.LeadRepository", lambda: repo)
    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository.get_by_department",
                        lambda *a: [{"role": "sales_development_rep", "name": "Jordan"}])
    jordan = MagicMock()
    monkeypatch.setattr("app.agents.registry.agent_for", lambda *a: jordan)
    monkeypatch.setattr("app.services.outreach.prospect_identity.check_buyer_site", lambda *a, **k: {
        "confirmed": False, "reason": "Own site describes a band, not software."})
    loop = MagicMock()
    weekly = WeeklyReview(loop)
    weekly._choose = MagicMock()
    result = weekly._prospect({"id": "co", "guardrails": {"sales_delivery": {
        "enabled": True, "buyer_segment": "B2B SaaS companies"}}}, {"id": "dept", "name": "Sales"},
        SALES, {"name": "Dana"}, {"segment": "B2B SaaS companies", "how_many": 1},
        {"max_leads_per_recovery": 3}, datetime.now(timezone.utc), existing=[lead])
    assert result["approached"] == [] and "band" in result["left"][0]["why"]
    jordan._find_contacts.assert_not_called()
    weekly._choose.assert_not_called()
    loop._play.assert_not_called()
    saved = repo.update.call_args.args[2]["qualification"]
    assert saved["original_evidence"] == "preserved"
    assert saved["sales_work"]["owner"] == "sales_development_rep"


def test_a_competitor_is_checked_without_a_segment_and_leaves_the_pipeline(monkeypatch):
    from datetime import datetime, timezone
    from app.services.departments.weekly import WeeklyReview
    from app.services.departments.charters import SALES
    lead = {"id": "rival", "company_name": "Rival", "target_domain": "rival.ai",
            "status": "researched", "qualification": {}}
    repo = MagicMock()
    repo.list_for_company.return_value = [lead]
    repo.update.side_effect = lambda lid, cid, data: {**lead, **data}
    monkeypatch.setattr("app.repositories.lead_repository.LeadRepository", lambda: repo)
    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository.get_by_department",
                        lambda *a: [{"role": "sales_development_rep", "name": "Jordan"}])
    monkeypatch.setattr("app.agents.registry.agent_for", lambda *a: MagicMock())
    seen = {}

    def check(name, domain, segment, **k):
        seen.update(segment=segment, **k)
        return {"confirmed": False, "competitor": True, "reason": "Competitor - sells AI SDRs"}
    monkeypatch.setattr("app.services.outreach.prospect_identity.check_buyer_site", check)
    loop = MagicMock()
    weekly = WeeklyReview(loop)
    weekly._choose = MagicMock()
    # No buyer segment on file: the competitor question is still asked, with what we sell.
    result = weekly._prospect({"id": "co", "description": "AI employees for sales",
                               "guardrails": {"sales_delivery": {"enabled": True}}},
                              {"id": "dept", "name": "Sales"}, SALES, {"name": "Dana"},
                              {"segment": "x", "how_many": 1}, {"max_leads_per_recovery": 3},
                              datetime.now(timezone.utc), existing=[lead])
    assert seen["segment"] is None and "AI employees" in seen["we_sell"]
    assert result["approached"] == [] and "Competitor" in result["left"][0]["why"]
    assert any(c.args[2] == {"status": "disqualified"} for c in repo.update.call_args_list)
    loop._play.assert_not_called()
