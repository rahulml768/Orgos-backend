"""Bounded employee delivery reads real history and cannot replay an attempted send."""
import json
from unittest.mock import MagicMock

import pytest

from app.agents.sales.outreach_specialist import OutreachSpecialist
from app.repositories.conversation_repository import MessageRepository


COPY = {"subject": "A product demo?", "body": "Hi Acme team,\nYour site describes team inbox software. Zavorik coordinates Marketing and Sales AI employees. Would a product demo next week be useful?\nRahul Mittal, Zavorik\nReply no thanks and I will stop."}
LEAD = {"id": "lead", "email": "hello@acme.example", "company_name": "Acme"}
COMPANY = {"name": "Zavorik", "description": "Zavorik coordinates Marketing and Sales AI employees."}
RESEARCH = "https://acme.example: Acme provides shared inbox software for business teams."
OUTBOUND = {"id": "sent", "direction": "outbound", "subject": "Our earlier note",
    "body": "Our actual prior email to Acme.", "sent_at": "2026-10-01T10:00:00+00:00"}


@pytest.fixture
def writer(monkeypatch):
    agent = OutreachSpecialist.__new__(OutreachSpecialist)
    agent.company_id = "company"
    state = {"lead": dict(LEAD), "convo": {"id": "conversation", "status": "awaiting_reply"},
             "messages": [dict(OUTBOUND)], "drafts": [], "checks": [], "check_result": {"unsupported": []}}
    agent._thread_for = lambda *args: (state["lead"], state["convo"], "ignored pasted fragment", "")
    monkeypatch.setattr(MessageRepository, "__init__", lambda self: None)
    monkeypatch.setattr(MessageRepository, "thread", lambda self, company, convo, **kwargs:
        state["messages"] if (company, convo) == ("company", "conversation") else [])

    def model(prompt, evidence, **kwargs):
        assert kwargs["include_company_context"] is False
        assert kwargs["critique_copy"] is False
        if prompt.startswith("Check recipient facts"):
            state["checks"].append((prompt, evidence))
            return state["check_result"]
        state["drafts"].append((prompt, evidence))
        return dict(COPY)
    agent._llm_json_ctx = MagicMock(side_effect=model)
    agent._send_outreach_email = MagicMock(return_value=({"status": "sent", "message_id": "gmail-id"}, {}))
    return agent, state


def followup(agent, **kwargs):
    return agent.deliver_followup(LEAD, COMPANY, RESEARCH, "Rahul Mittal, Zavorik", **kwargs)


def test_followup_uses_saved_sent_history_and_fresh_recipient_facts_only(writer):
    agent, state = writer
    state["lead"]["notes"] = "Discard stale invented claim about an acquisition."
    state["messages"].append({"direction": "outbound", "body": "Unsent promise of free custom integration"})
    result = followup(agent, purpose="Invite the recipient to a product demo next week.")
    assert result["status"] == "sent"
    prompt, evidence = state["drafts"][0]
    facts = json.loads(prompt.split("SUPPLIED FACTS:\n", 1)[1])
    assert facts["sender_description"] == COMPANY["description"]
    assert facts["authorized_purpose"] == "Invite the recipient to a product demo next week."
    assert "Our actual prior email to Acme." in facts["actual_saved_thread"]
    assert "Unsent promise" not in facts["actual_saved_thread"]
    assert "invented claim" not in prompt + evidence
    assert evidence == "RECIPIENT RESEARCH:\n" + RESEARCH
    assert "ignored pasted fragment" not in prompt
    agent._send_outreach_email.assert_called_once_with({"lead_id": "lead", "to": LEAD["email"],
        **COPY, "why_them": "Invite the recipient to a product demo next week."})


def test_double_escaped_paragraphs_are_readable_in_review_and_actual_delivery(writer):
    agent, _ = writer

    def model(prompt, evidence, **kwargs):
        if prompt.startswith("Check recipient facts"):
            assert "\nRahul Mittal, Zavorik\n" in prompt
            assert "\\nRahul Mittal" not in prompt
            return {"unsupported": []}
        return {**COPY, "body": COPY["body"].replace("\n", "\\n")}

    agent._llm_json_ctx.side_effect = model
    assert followup(agent)["status"] == "sent"
    delivered = agent._send_outreach_email.call_args.args[0]["body"]
    assert delivered == COPY["body"]
    agent._send_outreach_email.assert_called_once()


@pytest.mark.parametrize("case", ["missing_lead", "missing_conversation", "different_recipient", "draft_only", "disqualified",
    "opt_out", "closed", "needs_human", "needs_reply", "inbound_after_sent"])
def test_unready_saved_conversation_does_not_draft_or_send(writer, case):
    agent, state = writer
    if case == "missing_lead": state["lead"] = None
    if case == "missing_conversation": state["convo"] = None
    if case == "different_recipient": state["lead"]["email"] = "other@acme.example"
    if case == "disqualified": state["lead"]["status"] = "disqualified"
    if case == "draft_only": state["messages"] = [{"direction": "outbound", "body": "Unsent draft"}]
    if case == "opt_out": state["lead"]["do_not_contact"] = True
    if case in ("closed", "needs_human", "needs_reply"): state["convo"]["status"] = case
    if case == "inbound_after_sent": state["messages"].append({"direction": "inbound", "body": "Stop",
        "received_at": "2026-10-02T10:00:00+00:00"})
    assert followup(agent)["status"] in ("not_sent", "reply_received")
    agent._llm_json_ctx.assert_not_called()
    agent._send_outreach_email.assert_not_called()


def test_answered_older_reply_does_not_prevent_a_due_followup(writer):
    agent, state = writer
    state["messages"].insert(0, {"direction": "inbound", "body": "What does it do?",
        "received_at": "2026-09-30T10:00:00+00:00"})
    assert followup(agent)["status"] == "sent"
    assert "What does it do?" in state["drafts"][0][0]


@pytest.mark.parametrize("outcome", [{"status": "already_contacted"}, {"status": "reply_received"},
    {"status": "not_sent", "message": "Sales daily email limit reached."},
    {"status": "delivery_uncertain", "delivery_id": "claimed"},
    {"status": "not_sent", "delivery_id": "failed", "error": "Rewrite these unsupported product claims before sending: sync"},
    {"duplicate": True, "error": "Rewrite these unsupported product claims before sending: sync"}])
def test_delivery_outcome_never_replays_the_send_tool(writer, outcome):
    agent, _ = writer
    agent._send_outreach_email.return_value = (outcome, {})
    assert followup(agent) == outcome
    agent._send_outreach_email.assert_called_once()


def test_preprovider_claim_refusal_allows_only_copy_correction(writer):
    agent, state = writer
    refused = {"error": "Rewrite these unsupported product claims before sending: free CRM integration"}
    agent._send_outreach_email.side_effect = [(refused, {}), ({"status": "sent", "delivery_id": "one-attempt"}, {})]
    assert followup(agent)["status"] == "sent"
    assert agent._send_outreach_email.call_count == 2
    assert "free CRM integration" in state["drafts"][1][0]


def test_unsupported_recipient_observation_is_corrected_before_the_send_tool(writer):
    agent, state = writer
    state["check_result"] = {"unsupported": [{"text": "Your site describes team inbox software.", "reason": "unsupported"}]}
    assert followup(agent)["status"] == "not_sent"
    assert len(state["drafts"]) == 3
    agent._send_outreach_email.assert_not_called()


def test_unavailable_recipient_fact_check_cannot_send(writer):
    agent, state = writer
    state["check_result"] = {"unavailable": True}
    assert followup(agent)["status"] == "not_sent"
    assert len(state["drafts"]) == 1
    agent._send_outreach_email.assert_not_called()


def test_mechanical_copy_refusal_happens_before_any_send_attempt(writer):
    agent, state = writer
    agent._llm_json_ctx.side_effect = lambda *a, **kw: {"subject": "A demo?", "body": "word " * 100}
    assert followup(agent)["status"] == "not_sent"
    assert agent._llm_json_ctx.call_count == 3
    agent._send_outreach_email.assert_not_called()


def test_defaults_do_not_invent_a_next_week_campaign(writer):
    agent, state = writer
    followup(agent)
    facts = json.loads(state["drafts"][0][0].split("SUPPLIED FACTS:\n", 1)[1])
    assert "next week" not in facts["authorized_purpose"]
    assert "next week" not in facts["sender_description"]


def test_first_contact_honors_purpose_and_complete_sender_description(writer):
    agent, state = writer
    company = {**COMPANY, "description": "Known product fact. " * 1000 + "A fact at the end."}
    assert agent.deliver_first_contact(LEAD, company, RESEARCH, "Rahul Mittal, Zavorik",
        purpose="Invite to a product demo next week.")["status"] == "sent"
    facts = json.loads(state["drafts"][0][0].split("SUPPLIED FACTS:\n", 1)[1])
    assert facts["sender_description"] == company["description"]
    assert facts["authorized_purpose"] == "Invite to a product demo next week."
    assert facts["actual_saved_thread"] == ""


def test_batch_research_is_limited_to_the_actual_recipient(writer):
    agent, state = writer
    research = "### Other company (lead_id other)\nForeign acquisition claim.\n### Acme (lead_id lead)\n" + RESEARCH
    agent.deliver_first_contact(LEAD, COMPANY, research, "Rahul Mittal, Zavorik")
    assert "Foreign acquisition" not in state["drafts"][0][1]
    assert RESEARCH in state["drafts"][0][1]


def test_missing_recipient_in_batch_research_cannot_send(writer):
    agent, _ = writer
    result = agent.deliver_first_contact(LEAD, COMPANY, "### Other company (lead_id other)\nForeign fact.", "Rahul Mittal, Zavorik")
    assert result["status"] == "not_sent"
    agent._llm_json_ctx.assert_not_called()
    agent._send_outreach_email.assert_not_called()


def test_history_limit_cannot_be_mistaken_for_a_complete_thread(writer):
    agent, state = writer
    state["messages"] = [dict(OUTBOUND) for _ in range(500)]
    assert followup(agent)["status"] == "not_sent"
    agent._send_outreach_email.assert_not_called()
