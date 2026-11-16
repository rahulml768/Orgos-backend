"""Full human-hire pipeline: Human chip → form → draft → edit → publish → pipeline.

These are grounded service/agent short-circuits (no live LLM/DB). They prove the
happy path stays on the deterministic HR track instead of inventing US salary
or asking for a requisition id.
"""

from __future__ import annotations


REQ_ID = "fce0c21d-f597-4b72-b555-e101d6eb1caf"


def _base_req(**extra):
    req = {
        "id": REQ_ID,
        "title": "SEO Analyst – Marketing",
        "hire_type": "human",
        "company_id": "co1",
        "status": "open",
        "role_spec": {
            "owner_terms": {
                "location": "mohali,india",
                "comp_band": "20k",
                "work_arrangement": "On-site",
                "employment_type": "Full-time",
                "seniority": "Junior",
            },
            "mission": "Grow organic traffic",
        },
    }
    for k, v in extra.items():
        if k == "role_spec":
            req["role_spec"] = {**req["role_spec"], **v}
        else:
            req[k] = v
    return req


def test_full_pipeline_human_to_publish(monkeypatch):
    from app.services.hiring.hire_human_bootstrap import (
        bootstrap_human_hire,
        is_human_hire_settled_task,
        is_human_track_chip,
        reconstruct_human_hire_task,
    )
    from app.services.hiring.hire_listing_draft import (
        apply_listing_edit,
        draft_job_listing,
        is_hire_listing_edit_instruction,
        is_hire_pipeline_continue,
        is_hire_terms_continue,
        start_sourcing_grounded,
    )

    history = [
        {"role": "user", "content": "i need to hire an seo analyst for marketing team"},
        {
            "role": "assistant",
            "content": (
                "Should this be a human, a native AI agent, or a paid external agent?"
            ),
        },
    ]

    # ── 1) Human chip ────────────────────────────────────────────────────────
    assert is_human_track_chip("Human", history) is True
    task = reconstruct_human_hire_task("Human", history)
    assert "seo analyst" in task.lower()
    assert is_human_hire_settled_task(task) is True

    opened = {}

    class FakeOpenHS:
        # The real normaliser: the bootstrap now matches an open opening by it.
        from app.services.hiring.common import role_match_key
        role_match_key = staticmethod(role_match_key)

        def list_requisitions(self, *a, **k):
            return []

        def open_requisition(self, company_id, title, **kw):
            opened["title"] = title
            opened["hire_type"] = kw.get("hire_type")
            return {
                "id": REQ_ID,
                "title": title,
                "hire_type": "human",
                "role_spec": kw.get("role_spec") or {},
            }

    monkeypatch.setattr("app.services.hiring.hire_human_bootstrap.HiringService", FakeOpenHS)
    monkeypatch.setattr(
        "app.services.hiring.hire_human_bootstrap._hr_department_id", lambda c: "hr1",
    )
    monkeypatch.setattr(
        "app.services.hiring.hire_human_bootstrap._dept_id_by_name", lambda c, n: "mkt1",
    )

    boot = bootstrap_human_hire("co1", task, created_by="Harper")
    assert boot["hire_terms_intake"]["type"] == "hire_terms_intake"
    assert boot["hire_terms_intake"]["requisition_id"] == REQ_ID
    assert "form" in boot["reply"].lower() or "location" in boot["reply"].lower()
    assert opened["hire_type"] == "human"

    # ── 2) Form continue → draft listing ─────────────────────────────────────
    req = _base_req()
    store = {"req": req}

    terms_msg = (
        f"Hiring terms confirmed for SEO Analyst (requisition_id={REQ_ID}): "
        "location: mohali,india; comp_band: 20k; work_arrangement: On-site; "
        "employment_type: Full-time; seniority: Junior; headcount: 1; "
        "start_date: in 30 days; timezone: IST. Continue the human hire — have HR "
        "draft the recruiting job listing using ONLY these terms "
        "(no invented salary, location, or benefits)."
    )
    assert is_hire_terms_continue(terms_msg) is True

    class FakeDraftHS:
        @staticmethod
        def owner_terms(r):
            return (r.get("role_spec") or {}).get("owner_terms") or {}

        @staticmethod
        def missing_human_terms(r):
            return []

        class _reqs:
            @staticmethod
            def set_public(rid, patch):
                store["req"] = {**store["req"], **patch}
                if "role_spec" in patch:
                    store["req"]["role_spec"] = {
                        **(store["req"].get("role_spec") or {}),
                        **patch["role_spec"],
                    }
                return store["req"]

    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft._pick_requisition",
        lambda *a, **k: store["req"],
    )
    monkeypatch.setattr("app.services.hiring.hire_listing_draft.HiringService", FakeDraftHS)

    class DraftResp:
        class message:
            content = (
                "SEO Analyst – Junior\nLocation: mohali,india\nCompensation: 20k\n\n"
                "What You'll Own\n- Keyword research."
            )

        choices = [type("C", (), {"message": message})()]

    monkeypatch.setattr("app.agents.base.llm", lambda *a, **k: DraftResp())

    draft_reply, draft_action = draft_job_listing("co1", terms_msg)
    assert draft_action["type"] == "job_post_drafted"
    assert "mohali" in draft_reply.lower()
    assert "20k" in draft_reply.lower()
    assert "$70" not in draft_reply and "Remote US" not in draft_reply
    assert (store["req"].get("role_spec") or {}).get("job_listing_draft")

    # ── 3) Edit listing ──────────────────────────────────────────────────────
    edit_history = [
        {"role": "user", "content": "Edit the listing"},
        {
            "role": "assistant",
            "content": (
                "What should change in the SEO Analyst listing? "
                "Locked terms stay: location mohali,india, compensation 20k."
            ),
        },
    ]
    edit_msg = "ADD MORE IN WHAT YOU WILL OWN"
    assert is_hire_listing_edit_instruction(edit_msg, edit_history) is True

    class EditResp:
        class message:
            content = (
                "SEO Analyst – Junior\nLocation: mohali,india\nCompensation: 20k\n\n"
                "What You'll Own\n- Keyword research.\n- Own the SEO roadmap."
            )

        choices = [type("C", (), {"message": message})()]

    monkeypatch.setattr("app.agents.base.llm", lambda *a, **k: EditResp())

    edit_reply, edit_actions = apply_listing_edit("co1", edit_msg)
    assert "roadmap" in edit_reply.lower() or "what you'll own" in edit_reply.lower()
    assert "mohali" in edit_reply.lower() and "20k" in edit_reply.lower()
    assert "please provide the requisition" not in edit_reply.lower()
    assert any(a.get("type") == "job_post_drafted" for a in edit_actions)
    assert any(a.get("type") == "next_steps" for a in edit_actions)
    steps = next(a for a in edit_actions if a.get("type") == "next_steps")
    assert "Publish this listing" in steps["options"]

    # ── 4) Publish (LinkedIn not connected → careers + Connect card) ─────────
    assert is_hire_pipeline_continue("Publish this listing") is True

    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft._connected_providers", lambda *_: [],
    )
    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft._linkedin_connected", lambda *_: False,
    )
    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft._careers_publish_meta",
        lambda *_: {
            "company_slug": "acme",
            "job_slug": "seo-analyst-marketing",
            "careers_path": "/careers/acme/seo-analyst-marketing",
            "careers_url": "http://localhost:3000/careers/acme/seo-analyst-marketing",
        },
    )
    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft._verify_public_job", lambda *_: True,
    )

    class FakePubHS(FakeDraftHS):
        def publish_requisition(self, *a, **k):
            store["req"]["public_slug"] = "seo-analyst-marketing"
            store["req"]["published_at"] = "now"
            return {
                "published": True,
                "slug": "seo-analyst-marketing",
                "requisition": store["req"],
            }

        def get_requisition(self, *_):
            return store["req"]

        def pipeline(self, *_):
            return {"total": 0, "candidates_by_stage": {}}

    monkeypatch.setattr("app.services.hiring.hire_listing_draft.HiringService", FakePubHS)

    pub_reply, pub_actions = start_sourcing_grounded("co1", "Publish this listing")
    types = [a.get("type") for a in pub_actions]
    assert "job_post_ready" in types
    assert "connect_tool_suggestion" in types
    assert any(a.get("provider") == "linkedin" for a in pub_actions)
    assert "/careers/acme/seo-analyst-marketing" in pub_reply
    assert "none" in pub_reply.lower()  # connected tools
    ns = next(a for a in pub_actions if a.get("type") == "next_steps")
    assert "Start sourcing with confirmed terms" not in (ns.get("options") or [])

    # ── 5) Candidate pipeline ────────────────────────────────────────────────
    assert is_hire_pipeline_continue("Show the candidate pipeline") is True
    pipe_reply, pipe_actions = start_sourcing_grounded(
        "co1", "Show the candidate pipeline",
    )
    assert "pipeline" in pipe_reply.lower()
    assert "empty" in pipe_reply.lower()
    assert any(a.get("type") == "pipeline_report" for a in pipe_actions)


def test_harper_and_quinn_short_circuits_cover_pipeline(monkeypatch):
    """Agent.run() paths — not just services — must stay on the grounded track."""
    from app.agents.hr.director import HRDirector
    from app.agents.hr.talent_sourcer import TalentSourcer

    # Harper: human settled → form
    d = HRDirector.__new__(HRDirector)
    d.company_id = "co1"
    d.node = {"name": "Harper", "role": "hr_director", "department_id": "hr1"}
    d._orch_emit = None
    d._awaiting_owner_terms = False
    d._sandbox_started = False
    d._generated_assets = None
    d._artifacts = None
    d._children = []
    monkeypatch.setattr(
        "app.core.token_context.set_agent_ctx", lambda *a, **k: None, raising=False,
    )
    monkeypatch.setattr(
        "app.services.hiring.hire_human_bootstrap.bootstrap_human_hire",
        lambda *a, **k: {
            "reply": "Fill the form.",
            "hire_terms_intake": {
                "type": "hire_terms_intake",
                "requisition_id": REQ_ID,
                "title": "SEO Analyst",
            },
        },
    )
    monkeypatch.setattr(HRDirector, "_save_memory", lambda *a, **k: None)
    out = d.run(
        "Hire a human SEO Analyst for Marketing. Scope the role and research market.",
    )
    assert any(a.get("type") == "hire_terms_intake" for a in out["actions"])

    # Quinn: edit instruction → apply_listing_edit (never ask for req id via LLM tools)
    s = TalentSourcer.__new__(TalentSourcer)
    s.company_id = "co1"
    s.node = {
        "name": "Quinn",
        "role": "talent_acquisition_specialist",
        "department_id": "hr",
    }
    s._orch_emit = None
    s._sandbox_started = False
    s._generated_assets = None
    s._artifacts = None
    s._children = []
    monkeypatch.setattr(TalentSourcer, "_save_memory", lambda *a, **k: None)
    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft.apply_listing_edit",
        lambda *a, **k: (
            "Updated listing mohali 20k with more ownership bullets.",
            [
                {"type": "job_post_drafted", "requisition": REQ_ID},
                {
                    "type": "next_steps",
                    "options": [
                        "Start sourcing with confirmed terms",
                        "Publish this listing",
                        "Edit the listing",
                    ],
                },
            ],
        ),
    )
    out2 = s.run("ADD MORE IN WHAT YOU WILL OWN")
    assert "mohali" in (out2["output"] or "").lower()
    assert "requisition id" not in (out2["output"] or "").lower()
    assert any(a.get("type") == "job_post_drafted" for a in out2["actions"])
