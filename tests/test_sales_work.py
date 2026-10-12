"""The Sales work queue and business reports must agree about real lead work."""
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from app.services.outreach.sales_work import queue_priority, save_work, work_due, work_state
from app.services.departments.watchers import quiet_leads
from app.services.departments.weekly import week_numbers

NOW = datetime(2026, 10, 5, 5, tzinfo=timezone.utc)


def test_missing_contact_backoff_preserves_qualification_and_rotates_queue():
    row = {"id": "a", "status": "researched", "qualification": {"budget": "unknown"}}
    repo = Mock()
    def update(lead_id, company_id, fields):
        assert (lead_id, company_id) == ("a", "co")
        row.update(fields)
        return row
    repo.update.side_effect = update
    for attempt, days in enumerate([1, 2, 4, 7, 7], start=1):
        work = save_work(repo, "co", row, state="contact_missing", owner="sales_development_rep",
                         reason="No public email", now=NOW)
        assert work["contact_attempts"] == attempt
        assert work["next_review_at"] == (NOW + timedelta(days=days)).isoformat()
        assert not work_due(row, NOW)
        assert work_due(row, NOW + timedelta(days=days))
    assert row["qualification"]["budget"] == "unknown" and row["status"] == "researched"
    assert sorted([row, {"id": "untouched"}], key=queue_priority)[0]["id"] == "untouched"


def test_failed_work_save_is_not_reported_as_success():
    repo = Mock()
    repo.update.return_value = None
    with pytest.raises(RuntimeError, match="Could not save Sales work"):
        save_work(repo, "co", {"id": "a"}, state="fit_deferred", owner="sales_director",
                  reason="Competitor", now=NOW)


def test_watcher_respects_director_defer_then_reopens_when_due():
    lead = {"id": "a", "status": "researched", "captured_at": (NOW-timedelta(days=20)).isoformat(),
            "qualification": {"sales_work": {"next_review_at": (NOW+timedelta(days=7)).isoformat()}}}
    assert quiet_leads([lead], NOW, 5) == []
    assert quiet_leads([lead], NOW+timedelta(days=7), 5)[0]["id"] == "a"
    assert work_state({"qualification": "malformed"}) == {}


def test_internal_delivery_proof_is_retained_but_not_counted_as_customer_sales():
    test = {"id": "test", "source_detail": "sales-direct-self-test:run", "status": "replied",
            "captured_at": NOW.isoformat(), "pipeline": [{"stage": "replied", "at": NOW.isoformat()}]}
    business = {"id": "buyer", "status": "researched", "captured_at": NOW.isoformat()}
    receipt = {"type": "outreach_email", "status": "executed", "created_at": NOW.isoformat(),
               "payload": {"lead_id": "test"}, "execution_result": {"success": True, "status": "sent"}}
    numbers = week_numbers([test, business], [receipt], NOW, 5)
    assert numbers["this_week"]["new"] == 1 and numbers["this_week"]["replied"] == 0
    assert numbers["forecast"]["contacted_ever"] == 0 and numbers["emails"]["sent"] == 0
    assert test["status"] == "replied" and receipt["execution_result"]["status"] == "sent"


def test_sam_excludes_test_leads_and_their_conversation_queues(monkeypatch):
    from app.agents.sales.sales_analyst import SalesAnalyst
    from app.repositories.lead_repository import LeadRepository
    from app.repositories.conversation_repository import ConversationRepository
    monkeypatch.setattr(LeadRepository, "__init__", lambda self: None)
    monkeypatch.setattr(LeadRepository, "list_for_company", lambda *a, **k: [
        {"id": "business", "status": "researched", "company_name": "Buyer",
         "qualification": {"sales_work": {"state": "contact_missing",
                           "owner": "sales_development_rep", "reason": "No public email"}}},
        {"id": "agency", "company_name": "Agency", "status": "disqualified",
         "notes": "Could benefit from this product", "pipeline": [
             {"stage": "disqualified", "note": "Outside the confirmed buyer segment"}]},
        {"id": "test", "source_detail": "sales-runtime-self-test:run", "status": "replied"}])
    monkeypatch.setattr(ConversationRepository, "__init__", lambda self: None)
    monkeypatch.setattr(ConversationRepository, "awaiting_human", lambda *a, **k: [{"lead_id": "test"}])
    monkeypatch.setattr(ConversationRepository, "needing_reply", lambda *a, **k: [
        {"lead_id": "business"}, {"lead_id": "test"}])
    sam = SalesAnalyst.__new__(SalesAnalyst)
    sam.company_id = "co"
    sam._publish_table = Mock()
    result, _ = sam._pipeline_status({})
    assert result["total"] == 2 and result["reached"]["replied"] == 0
    assert result["needs_a_reply"] == 1 and result["waiting_on_a_human"] == 0
    assert result["saved_work"][0]["owner"] == "sales_development_rep"
    assert result["saved_work"][0]["reason"] == "No public email"
    assert result["closed_records"][0]["evidence"] == "Outside the confirmed buyer segment"


def test_pipeline_handback_preserves_counts_closed_identity_and_saved_owner():
    from app.agents.sales.sales_analyst import SalesAnalyst
    sam = SalesAnalyst.__new__(SalesAnalyst)
    sam._plan = ["pipeline_status"]
    sam._founder_register = "hinglish"
    sam._pipeline_owner_names = {"sales_development_rep": "Jordan"}
    sam._pipeline_snapshot = {"total": 3, "at_stage": {"researched": 2, "qualified": 0},
        "closed_records": [{"company": "Agency", "status": "disqualified", "evidence": "Outside target segment"}],
        "saved_work": [{"company": "Buyer", "state": "contact_missing", "owner": "sales_development_rep",
                        "reason": "No public email", "next_review_at": "2026-10-06T06:00:00+00:00"}]}
    # Deliberately corrupt old prose cannot override the saved tool evidence.
    text = sam._final_synthesis([{"role": "assistant", "content": "Buyer is disqualified. No pending work."}])
    assert text.startswith("Report ready hai") and "Total: 3" in text and "researched: 2" in text
    assert "Agency: disqualified" in text and "Buyer: contact_missing" in text
    assert "next owner: Jordan" in text and "Buyer is disqualified" not in text
    assert "qualified: 0" in text


def test_pipeline_returns_saved_buyer_sources_without_promoting_unconfirmed_records(monkeypatch):
    from app.agents.sales.sales_analyst import SalesAnalyst
    from app.repositories.lead_repository import LeadRepository
    from app.repositories.conversation_repository import ConversationRepository
    rows = [
        {"id": "known", "company_name": "Known Buyer", "status": "researched",
         "qualification": {"buyer_identity": {"confirmed": True,
             "source_url": "https://buyer.example/", "evidence": "Business software platform", "checked_at": "2026-10-09"}}},
        {"id": "unknown", "company_name": "Unknown Buyer", "status": "researched", "qualification": {}},
        {"id": "internal", "source_detail": "sales-direct-self-test:run", "status": "contacted"},
        {"id": "stopped", "company_name": "Stopped", "status": "researched", "do_not_contact": True},
    ]
    monkeypatch.setattr(LeadRepository, "__init__", lambda self: None)
    monkeypatch.setattr(LeadRepository, "list_for_company", lambda *a, **k: rows)
    monkeypatch.setattr(ConversationRepository, "__init__", lambda self: None)
    monkeypatch.setattr(ConversationRepository, "awaiting_human", lambda *a, **k: [])
    monkeypatch.setattr(ConversationRepository, "needing_reply", lambda *a, **k: [])
    sam = SalesAnalyst.__new__(SalesAnalyst)
    sam.company_id = "co"
    sam._publish_table = Mock()
    sam._plan = ["pipeline_status"]
    sam._founder_register = "en"
    result, _ = sam._pipeline_status({})
    assert result["at_stage"]["qualified"] == 0
    assert [r["lead_id"] for r in result["account_evidence"]] == ["known", "unknown"]
    assert result["account_evidence"][0]["buyer_identity"]["source_url"] == "https://buyer.example/"
    assert result["account_evidence"][1]["buyer_identity"] == {
        "confirmed": False, "source_url": "", "evidence": "", "checked_at": None}
    text = sam._final_synthesis([])
    assert "qualified: 0" in text and "https://buyer.example/" in text
    assert "Unknown Buyer [lead unknown]: researched; buyer identity unconfirmed" in text
    assert "Internal" not in text and "Stopped [lead" not in text
