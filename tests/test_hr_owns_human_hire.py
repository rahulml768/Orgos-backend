"""HR agents own the human-hire form + listing — not Alex alone."""

from app.agents.hr.director import HRDirector
from app.agents.hr.talent_sourcer import TalentSourcer


def test_harper_run_opens_form_for_settled_human(monkeypatch):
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
                "requisition_id": "r1",
                "title": "SEO Analyst",
            },
        },
    )
    monkeypatch.setattr(HRDirector, "_save_memory", lambda *a, **k: None)

    out = d.run("Hire SEO analyst for marketing - the owner said: Human")
    assert out["agent"] == "Harper"
    assert out["role"] == "hr_director"
    assert any(a.get("type") == "hire_terms_intake" for a in out["actions"])
    assert "form" in (out["output"] or "").lower()


def test_harper_run_opens_form_for_alex_rewritten_task(monkeypatch):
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
                "requisition_id": "r1",
                "title": "SEO Analyst",
            },
        },
    )
    monkeypatch.setattr(HRDirector, "_save_memory", lambda *a, **k: None)

    out = d.run(
        "Hire a human SEO Analyst for the Marketing team. Scope the role and "
        "research the talent market."
    )
    assert any(a.get("type") == "hire_terms_intake" for a in out["actions"])
    assert d._awaiting_owner_terms is True


def test_quinn_run_drafts_with_next_step_buttons(monkeypatch):
    s = TalentSourcer.__new__(TalentSourcer)
    s.company_id = "co1"
    s.node = {"name": "Quinn", "role": "talent_acquisition_specialist", "department_id": "hr"}
    s._orch_emit = None
    s._sandbox_started = False
    s._generated_assets = None
    s._artifacts = None
    s._children = []
    monkeypatch.setattr(
        "app.core.token_context.set_agent_ctx", lambda *a, **k: None, raising=False,
    )
    monkeypatch.setattr(TalentSourcer, "_save_memory", lambda *a, **k: None)

    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft.draft_job_listing",
        lambda *a, **k: (
            "Here's the listing for Mohali 20k.",
            {"type": "job_post_drafted", "requisition": "r1",
             "agent": "talent_acquisition_specialist"},
        ),
    )

    msg = (
        "Hiring terms confirmed for SEO Analyst (requisition_id=aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee): "
        "location: mohali; comp_band: 20k. Continue the human hire — draft the recruiting job listing."
    )
    out = s.run(msg)
    assert out["agent"] == "Quinn"
    assert "mohali" in (out["output"] or "").lower()
    assert any(a.get("type") == "job_post_drafted" for a in out["actions"])
    assert any(a.get("type") == "next_steps" for a in out["actions"])
    steps = next(a for a in out["actions"] if a.get("type") == "next_steps")
    assert "Start sourcing with confirmed terms" in steps["options"]


def test_quinn_start_sourcing_keeps_owner_terms(monkeypatch):
    s = TalentSourcer.__new__(TalentSourcer)
    s.company_id = "co1"
    s.node = {"name": "Quinn", "role": "talent_acquisition_specialist", "department_id": "hr"}
    s._orch_emit = None
    s._sandbox_started = False
    s._generated_assets = None
    s._artifacts = None
    s._children = []
    monkeypatch.setattr(TalentSourcer, "_save_memory", lambda *a, **k: None)

    monkeypatch.setattr(
        "app.services.hiring.hire_listing_draft.start_sourcing_grounded",
        lambda *a, **k: (
            "Sourcing started. Location: mohali,india. Compensation: 20k. "
            "I will not rewrite this into Remote US or a $70–90k band.",
            [{"type": "sourcing_started", "terms_used": {"location": "mohali,india", "comp_band": "20k"}}],
        ),
    )

    out = s.run("Start sourcing with confirmed terms")
    text = out["output"] or ""
    assert "mohali" in text.lower()
    assert "20k" in text.lower()
    assert any(a.get("type") == "sourcing_started" for a in out["actions"])
    terms = next(a for a in out["actions"] if a.get("type") == "sourcing_started")["terms_used"]
    assert terms["location"] == "mohali,india"
    assert terms["comp_band"] == "20k"
