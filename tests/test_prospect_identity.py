"""Business membership and competing-product overlap are different judgments."""
import json

import pytest

from app.services.outreach import prospect_identity as identity


def test_inventory_saas_membership_is_about_the_business_not_its_buyers_or_our_product(monkeypatch):
    source = "StockCloud provides hosted subscription inventory and order-management software for retailers and manufacturers."
    monkeypatch.setattr(identity, "read_page", lambda url: {"url": url, "text": source})
    calls = []
    def judge(instruction, evidence):
        facts = json.loads(evidence)
        calls.append((instruction, facts))
        # Without this contract, reproduce the actual mistaken model decision:
        # selling to retailers and having a different product was called nonmembership.
        understands_membership = (
            "prospect business itself" in instruction
            and "NOT the prospect's customers or target audience" in instruction
            and "inventory SaaS sold to businesses is a B2B SaaS company" in instruction
            and "retailers or manufacturers rather than other SaaS companies" in instruction
            and "Segment membership and competitor status are INDEPENDENT judgments" in instruction
            and "product unlike ours is NOT a segment-membership failure" in instruction
            and "agency, consultant or directory" in instruction)
        assert facts["buyer_segment"] == "B2B SaaS companies"
        assert facts["website_excerpts"][0]["text"] == source
        return {"matches_segment": understands_membership, "sells_what_we_sell": False,
                "reason": "Own inventory subscription software is business SaaS; its core inventory job differs from the sender's Marketing and Sales jobs.",
                "evidence_ids": [0]}
    result = identity.check_buyer_site("StockCloud", "stockcloud.example", "B2B SaaS companies",
        ask=judge, we_sell="AI employees for Marketing and Sales")
    assert result["confirmed"] is True and result["competitor"] is False
    assert result["evidence"] == source and len(calls) == 1


@pytest.mark.parametrize("member,competitor,confirmed", [
    (True, False, True), (True, True, False), (False, False, False), (False, True, False)])
def test_prompt_clarification_preserves_each_actual_model_verdict(monkeypatch, member, competitor, confirmed):
    monkeypatch.setattr(identity, "read_page", lambda url: {
        "url": url, "text": "The proposed business describes its actual product and customer work here."})
    result = identity.check_buyer_site("Business", "business.example", "B2B SaaS companies",
        ask=lambda *args: {"matches_segment": member, "sells_what_we_sell": competitor,
                           "reason": "Independent source assessment.", "evidence_ids": [0]},
        we_sell="AI Marketing and Sales work")
    assert result["confirmed"] is confirmed
    assert result["competitor"] is competitor


@pytest.mark.parametrize("ids", [[], [99], [True], "0", None])
def test_membership_without_valid_website_excerpt_still_fails_closed(monkeypatch, ids):
    monkeypatch.setattr(identity, "read_page", lambda url: {
        "url": url, "text": "The business sells inventory software by subscription to retailers."})
    result = identity.check_buyer_site("Business", "business.example", "B2B SaaS companies",
        ask=lambda *args: {"matches_segment": True, "sells_what_we_sell": False, "evidence_ids": ids},
        we_sell="AI Marketing and Sales work")
    assert result["confirmed"] is False


def test_own_competitor_list_still_refuses_without_model_or_site_override(monkeypatch):
    monkeypatch.setattr(identity, "read_page", lambda *args: pytest.fail("Tracked competitor was re-argued from a site"))
    result = identity.check_buyer_site("Rival AI", "rival.ai", "B2B SaaS companies",
        competitors=["Rival AI"], ask=lambda *args: pytest.fail("Tracked competitor was re-argued by a model"),
        we_sell="AI Marketing and Sales work")
    assert result["confirmed"] is False and result["competitor"] is True
