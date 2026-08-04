"""Hire-terms continue drafts a listing without the full multi-agent SSE."""

from app.services.hire_listing_draft import (
    draft_job_listing,
    is_hire_terms_continue,
    _pick_requisition,
)


def test_is_hire_terms_continue_matches_form_submit_message():
    msg = (
        "Hiring terms confirmed for SEO Analyst – Marketing: location: mohali,india; "
        "comp_band: 20k; work_arrangement: On-site. Continue the human hire — have HR "
        "draft the recruiting job listing using ONLY these terms."
    )
    assert is_hire_terms_continue(msg) is True


def test_plain_hire_ask_is_not_continue():
    assert is_hire_terms_continue("i need to hire seo analyst for my marketing team") is False


def test_draft_uses_only_owner_terms(monkeypatch):
    req = {
        "id": "req1",
        "title": "SEO Analyst – Marketing",
        "hire_type": "human",
        "role_spec": {
            "owner_terms": {
                "location": "mohali,india",
                "comp_band": "20k",
                "work_arrangement": "On-site",
            },
            "mission": "Grow organic traffic",
        },
    }
    monkeypatch.setattr(
        "app.services.hire_listing_draft._pick_requisition",
        lambda company_id, message: req,
    )

    seen = {}

    class FakeResp:
        class message:
            content = "JOIN US as SEO Analyst in mohali,india. Comp 20k. On-site."

        choices = [type("C", (), {"message": message})()]

    def fake_llm(messages, *a, **k):
        seen["prompt"] = messages[-1]["content"]
        return FakeResp()

    monkeypatch.setattr("app.agents.base.llm", fake_llm)

    reply, action = draft_job_listing("co1", "Hiring terms confirmed for SEO Analyst")
    assert "20k" in seen["prompt"] and "mohali,india" in seen["prompt"]
    assert "never invent" in seen["prompt"].lower()
    assert "mohali" in reply.lower() or "20k" in reply
    assert action["type"] == "job_post_drafted"
    assert action["terms_used"]["location"] == "mohali,india"
    assert action["terms_used"]["comp_band"] == "20k"


def test_draft_without_req_explains_gap(monkeypatch):
    monkeypatch.setattr(
        "app.services.hire_listing_draft._pick_requisition",
        lambda *a, **k: None,
    )
    reply, action = draft_job_listing("co1", "Hiring terms confirmed for SEO")
    assert "couldn't find" in reply.lower() or "could not find" in reply.lower()
    assert action["type"] == "error"
