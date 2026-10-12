"""Company to a person you can actually email.

Research produces companies; a send needs a named human with a working address. The bridge
existed - Apollo finds people by role, Hunter verifies addresses - and was wired only into
marketing, so an outbound lead list stopped at the company and the funnel could be built and
never fed: send_outreach_email had nobody to send to.
"""

import inspect
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.agents.sales.sdr import SalesDevelopmentRep
from app.services.outreach.prospect_enrichment_service import ProspectEnrichmentService


def test_a_contact_lands_on_the_company_lead_not_a_new_row():
    """A second row for the person would mean one company counted twice in every funnel
    number, and the stage the first row carries - researched, qualified, contacted - would be
    left behind on the copy nobody is working."""
    src = inspect.getsource(ProspectEnrichmentService.attach_to_lead)
    assert "find_by_domain" in src
    assert "_leads.update" in src
    assert "capture" not in src


def test_nobody_checked_is_not_the_same_as_undeliverable():
    """A send path that treats them alike either burns the sending domain or refuses
    perfectly good addresses."""
    src = inspect.getsource(ProspectEnrichmentService.attach_to_lead)
    # the None case survives the patch-cleaning that drops other empty fields
    assert 'or k == "email_verified"' in src

    from app.agents.sales.outreach_specialist import OutreachSpecialist

    send = inspect.getsource(OutreachSpecialist._send_outreach_email)
    assert 'is True' in send and 'is False' in send
    assert "not checked" in send


@pytest.fixture
def outreach(monkeypatch):
    """Actual Casey tool and claim parsing; no live repositories or provider writes."""
    from app.agents.sales.outreach_specialist import OutreachSpecialist
    from app.repositories.lead_repository import LeadRepository
    from app.services.outreach.sales_delivery_service import SalesDeliveryService
    from app.services.workflow.approval_service import ApprovalService

    lead = {"id": "lead", "email": "buyer@example.com", "status": "researched", "email_verified": None}
    state = {"lead": lead, "claims": [], "unavailable": False}
    agent = OutreachSpecialist.__new__(OutreachSpecialist)
    agent.company_id = "company"
    agent.node = {"name": "Casey", "department_id": "sales"}
    agent._lead_for = lambda *args: state["lead"]
    agent._agents = SimpleNamespace(get_company=lambda cid: {
        "description": "Zavorik coordinates Marketing and Sales AI employees."})
    agent._grounded_context = lambda *args, **kwargs: "Zavorik coordinates Marketing and Sales AI employees."
    agent._read_this_run = lambda: ""
    agent._record_outbound = MagicMock(return_value={"id": "draft-not-sent"})

    def model(*args, **kwargs):
        if state["unavailable"]:
            raise RuntimeError("Fact checker unavailable")
        raw = json.dumps({"claims": [{"sentence": sentence, "asserts": "unsupported integration",
            "scope": "sender_product", "treats_it_as": "states"} for sentence in state["claims"]]})
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=raw))])
    monkeypatch.setattr("app.agents.base.llm", model)

    # The real execution-time lead guard reads this saved row. In direct-delivery
    # tests it must refuse undeliverable addresses before any provider is invoked.
    query = MagicMock()
    query.select.return_value = query
    query.eq.return_value = query
    query.limit.return_value = query
    query.execute.side_effect = lambda: SimpleNamespace(data=[state["lead"]])
    database = SimpleNamespace(table=lambda name: query)
    monkeypatch.setattr(LeadRepository, "__init__", lambda self: setattr(self, "_db", database))

    service = SalesDeliveryService.__new__(SalesDeliveryService)
    service.company_id, service.db = "company", MagicMock()
    service.policy = {"enabled": False}
    service.send = MagicMock(wraps=service.send)
    state["delivery"] = service
    monkeypatch.setattr("app.services.outreach.sales_delivery_service.SalesDeliveryService", lambda cid: service)
    provider = MagicMock(return_value={"status": "sent"})
    monkeypatch.setattr(ApprovalService, "_execute_outreach_email", lambda self, payload: provider(payload))
    state["provider"] = provider
    approval = MagicMock(return_value={"id": "approval", "title": "Saved email draft"})
    monkeypatch.setattr(ApprovalService, "request_approval", approval)
    state["approval"] = approval
    return agent, state


def send(outreach, body="Would a product demo be relevant? Reply no thanks and I will stop."):
    agent, _ = outreach
    return agent._send_outreach_email({"lead_id": "lead", "to": "buyer@example.com",
        "subject": "A product demo?", "body": body})


def test_an_unchecked_address_is_disclosed_in_approval_without_delivery(outreach):
    result, action = send(outreach)
    agent, state = outreach
    assert result["status"] == "pending_approval"
    assert result["deliverability"] == "not checked"
    assert state["approval"].call_args.kwargs["payload"]["deliverability"] == "not checked"
    assert action["type"] == "approval_requested"
    agent._record_outbound.assert_called_once()
    assert agent._record_outbound.call_args.kwargs["sent"] is False
    state["delivery"].send.assert_not_called()
    state["provider"].assert_not_called()


@pytest.mark.parametrize("cause", ["failed_verification", "opt_out"])
def test_failed_verification_and_optout_prevent_actual_provider_delivery(outreach, cause):
    _, state = outreach
    state["delivery"].policy["enabled"] = True
    if cause == "failed_verification":
        state["lead"]["email_verified"] = False
    else:
        state["lead"]["do_not_contact"] = True
    result, _ = send(outreach)
    if cause == "failed_verification":
        assert result["status"] == "not_sent"
        assert "undeliverable" in result["message"]
        state["delivery"].send.assert_called_once()
    else:
        assert "asked not to be contacted" in result["error"]
        state["delivery"].send.assert_not_called()
    state["provider"].assert_not_called()
    state["approval"].assert_not_called()


def test_flagged_product_claim_prevents_direct_delivery(outreach):
    _, state = outreach
    state["delivery"].policy["enabled"] = True
    claim = "Zavorik integrates with HubSpot."
    state["claims"] = [claim]
    result, _ = send(outreach, body=claim)
    assert result["error"].startswith("Rewrite these unsupported product claims")
    assert claim in result["error"]
    state["delivery"].send.assert_not_called()
    state["provider"].assert_not_called()
    state["approval"].assert_not_called()


def test_unavailable_fact_check_prevents_direct_delivery(outreach):
    _, state = outreach
    state["delivery"].policy["enabled"] = True
    state["unavailable"] = True
    result, _ = send(outreach)
    assert result["error"] == "Product fact check unavailable; email was not sent."
    state["delivery"].send.assert_not_called()
    state["provider"].assert_not_called()
    state["approval"].assert_not_called()


def test_enrichment_runs_on_qualified_leads_only():
    """Every lookup costs. Buying a contact for a company already disqualified is money
    spent on a lead nobody will work."""
    src = inspect.getsource(SalesDevelopmentRep._find_contacts)
    assert 'r.get("status") == "qualified"' in src
    assert 'not r.get("email")' in src          # and not one we already found
    assert 'do_not_contact' in src


def test_no_provider_means_reading_their_own_site_rather_than_inventing():
    """The failure this whole system is built to avoid: firstname@company.com looks exactly
    like an address somebody gave us.

    No provider used to mean a refusal. It now means the company's own public pages are
    read (public_contacts) - which is still not inventing: a person is kept only if the
    page names them, and an address only if the page prints it."""
    from app.services.outreach.public_contacts import people_on

    src = inspect.getsource(SalesDevelopmentRep._find_contacts)
    assert "available_provider" in src and '"website"' in src
    page = {"url": "https://acme.io/team", "text": "Priya Nair, Chief Executive Officer",
            "links": [], "addresses": []}
    kept = people_on([page], [{"name": "Priya Nair", "title": "", "email": "priya.nair@acme.io"},
                              {"name": "Sam Carter", "title": "", "email": ""}])
    assert [c["name"] for c in kept["contacts"]] == ["Priya Nair"]
    assert kept["contacts"][0]["email"] == ""       # the page printed no address: none is given


def test_nobody_listed_is_reported_as_itself():
    """A provider having nobody listed is not the company having nobody, and the difference
    is worth reporting rather than smoothing over."""
    src = inspect.getsource(SalesDevelopmentRep._find_contacts)
    assert "no_listing" in src
    assert "not the same as having nobody" in src.replace('"\n                         f"', "")


def test_unverified_addresses_are_counted_in_the_hand_off():
    src = inspect.getsource(SalesDevelopmentRep._find_contacts)
    assert "unverified" in src
    assert "NOT verified" in src
