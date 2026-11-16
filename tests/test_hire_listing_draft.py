"""Hire-terms continue drafts a listing without the full multi-agent SSE."""

from app.services.hiring.hire_listing_draft import (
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
        "app.services.hiring.hire_listing_draft._pick_requisition",
        lambda company_id, message: req,
    )

    seen = {}

    class FakeResp:
        class message:
            content = "JOIN US as SEO Analyst in mohali,india. Comp 20k. On-site."

        choices = [type("C", (), {"message": message})()]

    def fake_llm(messages, *a, **k):
        # The drafting call; a later pass over the draft must not overwrite what it was asked.
        seen.setdefault("prompt", messages[-1]["content"])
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
        "app.services.hiring.hire_listing_draft._pick_requisition",
        lambda *a, **k: None,
    )
    reply, action = draft_job_listing("co1", "Hiring terms confirmed for SEO")
    assert "couldn't find" in reply.lower() or "could not find" in reply.lower()
    assert action["type"] == "error"


def test_listing_edit_instruction_detected():
    from app.services.hiring.hire_listing_draft import is_hire_listing_edit_instruction

    history = [
        {"role": "assistant", "content": (
            "What should change in the SEO Analyst listing? Locked terms stay: "
            "location mohali, compensation 20k."
        )},
    ]
    assert is_hire_listing_edit_instruction("ADD MORE IN WHAT YOU WILL OWN", history) is True
    assert is_hire_listing_edit_instruction("ADD MORE IN WHAT YOU WILL OWN") is True
    assert is_hire_listing_edit_instruction("Publish this listing", history) is False


def test_apply_listing_edit_keeps_locked_terms(monkeypatch):
    from app.services.hiring.hire_listing_draft import apply_listing_edit

    req = {
        "id": "req1",
        "title": "SEO Analyst – Marketing",
        "hire_type": "human",
        "company_id": "co1",
        "role_spec": {
            "owner_terms": {
                "location": "mohali,india",
                "comp_band": "20k",
                "work_arrangement": "On-site",
            },
            "job_listing_draft": (
                "SEO Analyst\nLocation: mohali,india\nCompensation: 20k\n\n"
                "What You'll Own\n- Do keyword research."
            ),
        },
    }
    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft._pick_requisition",
        lambda *a, **k: req,
    )
    persisted = {}

    class FakeHS:
        @staticmethod
        def owner_terms(r):
            return (r.get("role_spec") or {}).get("owner_terms") or {}

        @staticmethod
        def missing_human_terms(r):
            return []

        class _reqs:
            @staticmethod
            def set_public(rid, patch):
                persisted["patch"] = patch
                return {**req, **patch}

    monkeypatch.setattr("app.services.hiring.hire_listing_draft.HiringService", FakeHS)

    class FakeResp:
        class message:
            content = (
                "SEO Analyst\nLocation: mohali,india\nCompensation: 20k\n\n"
                "What You'll Own\n- Do keyword research.\n- Own the SEO roadmap."
            )

        choices = [type("C", (), {"message": message})()]

    monkeypatch.setattr("app.agents.base.llm", lambda *a, **k: FakeResp())

    reply, actions = apply_listing_edit("co1", "ADD MORE IN WHAT YOU WILL OWN")
    assert "mohali" in reply.lower()
    assert "20k" in reply.lower()
    assert "need a requisition id from you" not in reply.lower() or "do not need" in reply.lower()
    assert "please provide the requisition" not in reply.lower()
    assert any(a.get("type") == "job_post_drafted" for a in actions)
    assert any(a.get("type") == "next_steps" for a in actions)
    assert "job_listing_draft" in (persisted.get("patch") or {}).get("role_spec", {})


def test_publish_without_linkedin_emits_connect(monkeypatch):
    from app.services.hiring.hire_listing_draft import start_sourcing_grounded

    req = {
        "id": "req1",
        "title": "SEO Analyst – Marketing",
        "hire_type": "human",
        "company_id": "co1",
        "role_spec": {
            "owner_terms": {
                "location": "mohali,india",
                "comp_band": "20k",
                "work_arrangement": "On-site",
            },
            "job_listing_draft": "SEO Analyst in mohali. Comp 20k.",
        },
    }
    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft._pick_requisition",
        lambda *a, **k: req,
    )
    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft._connected_providers",
        lambda *_: [],
    )
    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft._linkedin_connected",
        lambda *_: False,
    )

    class FakeHS:
        def publish_requisition(self, *a, **k):
            return {"published": True, "slug": "seo-analyst",
                    "requisition": {**req, "public_slug": "seo-analyst", "published_at": "now"}}

        def get_requisition(self, *_):
            return {**req, "public_slug": "seo-analyst", "published_at": "now"}

        @staticmethod
        def owner_terms(r):
            return (r.get("role_spec") or {}).get("owner_terms") or {}

        @staticmethod
        def missing_human_terms(r):
            return []

    monkeypatch.setattr("app.services.hiring.hire_listing_draft.HiringService", FakeHS)

    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft._careers_publish_meta",
        lambda *_: {
            "company_slug": "acme",
            "job_slug": "seo-analyst",
            "careers_path": "/careers/acme/seo-analyst",
            "careers_url": "http://localhost:3000/careers/acme/seo-analyst",
        },
    )
    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft._verify_public_job",
        lambda *_: True,
    )

    reply, actions = start_sourcing_grounded("co1", "Publish this listing")
    types = [a.get("type") for a in actions]
    assert "job_post_ready" in types
    assert "connect_tool_suggestion" in types
    assert any(a.get("provider") == "linkedin" for a in actions)
    assert "connected tools" in reply.lower()
    assert "none" in reply.lower()
    assert "/careers/acme/seo-analyst" in reply
    # Must not recycle Start sourcing / Publish / Edit loop as the only CTA.
    ns = next(a for a in actions if a.get("type") == "next_steps")
    assert "Start sourcing with confirmed terms" not in (ns.get("options") or [])
