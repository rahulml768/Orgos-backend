"""A salary band is not something to default.

Asked to hire, the team offered "$65k-$85k" and "Remote US" without asking - to a
founder who never named a country or budget. Soft brief text was not enough; tools
now refuse the job post until record_hire_terms has the owner's words.
"""

from app.agents.hr.director import HRDirector
from app.agents.hr.talent_sourcer import TalentSourcer
from app.services.hiring.hiring_service import HiringService


def _director(task="remote India, 8-12 LPA budget"):
    d = HRDirector.__new__(HRDirector)
    d.company_id = "test-co"
    d.node = {"name": "Harper", "department_id": "hr-dept"}
    d._task = task
    d._build_team_brief = lambda: "  - (test)"
    return d


def _sourcer(req):
    s = TalentSourcer.__new__(TalentSourcer)
    s.company_id = "co1"
    s.node = {"name": "Quinn", "department_id": "hr"}

    class Hiring:
        def get_requisition(self, rid):
            return req if rid == "req1" else None

    s._hiring_svc = Hiring()
    s._synth = lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("draft must not synth without owner terms"))
    return s


# ── Brief still names the rule (short form) ───────────────────────────────────

def test_brief_still_forbids_defaulting_comp_and_location():
    brief = _director()._role_brief()
    assert "COMP AND LOCATION ARE NOT YOURS TO DEFAULT" in brief
    assert "sensible default" in brief.lower()
    assert "research_talent_market" in brief
    assert "NEVER state an unconfirmed value as a fact" in brief
    assert "invent nothing" in brief.lower()


def test_human_track_stops_before_sourcing():
    said = HRDirector._after_track("human").lower()
    assert "stop" in said
    assert "open_requisition" in said
    assert "form" in said
    assert "location" in said and "compensation" in said
    assert "free text" in said or "do not ask" in said


# ── Service: missing terms ────────────────────────────────────────────────────

def test_human_req_without_terms_is_not_ready():
    req = {"hire_type": "human", "role_spec": {}}
    assert HiringService.missing_human_terms(req) == ["location", "comp_band"]


def test_native_agent_needs_no_human_terms():
    assert HiringService.missing_human_terms({"hire_type": "agent"}) == []


def test_recorded_terms_clear_the_gap(monkeypatch):
    saved = {}

    class FakeReqs:
        def get_by_id(self, rid):
            return {"id": rid, "hire_type": "human", "role_spec": {}}

        def set_public(self, rid, patch):
            saved.update(patch)
            return {"id": rid, "hire_type": "human", **patch}

    svc = HiringService()
    svc._reqs = FakeReqs()
    out = svc.record_owner_terms(
        "req1", location="Remote India", comp_band="8-12 LPA",
        owner_said="remote India, 8-12 LPA", by="Harper")

    assert out["role_spec"]["owner_terms"]["location"] == "Remote India"
    assert HiringService.missing_human_terms(out) == []


# ── Director: record_hire_terms grounded in owner words ───────────────────────

def test_invented_remote_us_is_refused(monkeypatch):
    monkeypatch.setattr("app.agents.hr.director.HiringService.record_owner_terms",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("must not write invented terms")))
    d = _director(task="i need to hire an seo analyst - the owner said: human")
    res, _ = d._record_hire_terms({
        "requisition_id": "req1",
        "location": "Remote US",
        "comp_band": "$65,000 – $85,000",
    })
    assert "error" in res
    assert "inference" in res["error"]


def test_owners_words_are_recorded(monkeypatch):
    monkeypatch.setattr(
        "app.agents.hr.director.HiringService.record_owner_terms",
        lambda *a, **k: {
            "id": "req1", "hire_type": "human",
            "role_spec": {"owner_terms": {
                "location": "Remote India", "comp_band": "8-12 LPA"}},
        })
    monkeypatch.setattr(
        "app.agents.hr.director.HiringService.missing_human_terms",
        lambda req: [])
    monkeypatch.setattr(
        "app.agents.hr.director.HiringService.owner_terms",
        lambda req: req["role_spec"]["owner_terms"])

    d = _director(task="lets do remote India at 8-12 LPA")
    res, action = d._record_hire_terms({
        "requisition_id": "req1",
        "location": "remote India",
        "comp_band": "8-12 LPA",
        "owner_said": "lets do remote India at 8-12 LPA",
    })
    assert "error" not in res
    assert action["type"] == "hire_terms_recorded"


# ── Quinn: draft blocked without terms ────────────────────────────────────────

def test_job_post_refused_without_owner_terms():
    s = _sourcer({"id": "req1", "hire_type": "human", "title": "SEO Analyst",
                  "role_spec": {}})
    res, action = s._draft_job_post({"requisition_id": "req1"})
    assert res["error"] == "owner_terms_required"
    assert "location" in res["missing"] and "comp_band" in res["missing"]
    assert action["type"] == "error"


def test_job_post_uses_only_recorded_terms():
    terms = {"location": "Remote India", "comp_band": "8-12 LPA"}
    seen = {}

    s = _sourcer({
        "id": "req1", "hire_type": "human", "title": "SEO Analyst",
        "location": "Remote India",
        # Terms are one gate; the steps the company runs are the other. A post that goes
        # out before either is answered is a post whose replies have nowhere to go.
        "role_spec": {"owner_terms": terms,
                      "hiring_process": {"steps": [
                          {"key": "screen", "name": "Screen", "stage": "screened"}]}},
    })
    s._synth = lambda prompt, **k: seen.setdefault("prompt", prompt) or "a grounded post"
    res, _ = s._draft_job_post({"requisition_id": "req1"})

    assert "error" not in res
    assert "Remote India" in seen["prompt"] and "8-12 LPA" in seen["prompt"]
    assert "never invent" in seen["prompt"].lower()


def test_job_post_waits_for_the_hiring_steps_too():
    """Terms recorded, process not: the role still cannot be advertised. A candidate told
    'we will be in touch about next steps' by a company that has not decided what those
    are is how a pipeline fills up with people nobody can move."""
    s = _sourcer({
        "id": "req1", "hire_type": "human", "title": "SEO Analyst",
        "location": "Remote India",
        "role_spec": {"owner_terms": {"location": "Remote India", "comp_band": "8-12 LPA"}},
    })
    res, action = s._draft_job_post({"requisition_id": "req1"})
    assert res["error"] == "hiring_process_required"
    assert action["type"] == "error"


# ── No Notion detour while the hire-terms form is pending ─────────────────────

def test_harper_cannot_delegate_while_awaiting_owner_terms():
    d = _director()
    d._awaiting_owner_terms = True
    res, action = d._delegate(
        {"target": "Quinn", "subtask": "Create a Notion talent market report"}, [])
    assert res["error"] == "owner_terms_required"
    assert "form" in res["instruction"].lower()
    assert action["type"] == "error"
    assert action["tool"] == "delegate_to"


def test_quinn_cannot_use_notion_for_hiring():
    s = _sourcer({"id": "req1", "hire_type": "human", "role_spec": {}})
    res, action = s._use_external_tool({
        "provider": "notion",
        "goal": "Create a Notion page titled SEO Analyst Talent Market Report",
    })
    assert res["error"] == "provider_not_for_sourcing"
    assert "notion" in res["instruction"].lower()
    assert action["type"] == "error"


# ── No market-research / hiring-plan dump before the form ─────────────────────

def test_human_choice_blocks_research_before_terms():
    d = _director(task="Hire SEO analyst for Marketing - the owner said: Human")
    res, action = d._execute_extra("research_talent_market", {
        "role": "SEO Analyst", "questions": ["salary bands"],
    })
    assert res["error"] == "owner_terms_required"
    assert action["tool"] == "research_talent_market"


def test_human_choice_blocks_plan_hiring_before_terms():
    d = _director(task="Hire SEO analyst - the owner said: Human")
    res, action = d._execute_extra("plan_hiring", {
        "objective": "fill SEO role", "requisition_id": "req1",
    })
    assert res["error"] == "owner_terms_required"
    assert action["tool"] == "plan_hiring"


def test_terms_confirmed_turn_allows_research_gate_clear():
    """After the form submit continue message, research is no longer pre-blocked."""
    d = _director(task=(
        "Hiring terms confirmed for SEO Analyst: location: Mohali; comp_band: 20k. "
        "Continue the human hire — draft the recruiting job listing."
    ))
    assert d._should_wait_for_owner_terms() is False
