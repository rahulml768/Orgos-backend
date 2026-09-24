from types import SimpleNamespace

import pytest

from app.agents.ceo.agent import CeoAgent
from app.agents.job_file import JobFile


def make_session(monkeypatch, *, sales_primary=True):
    import app.agents.ceo.agent as ceo
    from app.repositories.agent_repository import AgentRepository
    from app.services.company.ephemeral_agent_service import EphemeralAgentService

    teams = {
        "Marketing": {"dept": {"id": "m", "name": "Marketing"}, "is_new": False},
        "Sales": {"dept": {"id": "s", "name": "Sales"}, "is_new": False,
                  "primary_agent": {"id": "s1", "name": "Sales lead", "role": "sales_director"}
                  if sales_primary else None},
    }
    monkeypatch.setattr(EphemeralAgentService, "ensure_department",
                        lambda self, company, name, task, session: teams[name])
    monkeypatch.setattr(AgentRepository, "get_by_department", lambda *args: [])
    monkeypatch.setattr(ceo, "_invalidate_snapshot", lambda *args: None)
    monkeypatch.setattr(ceo, "_use_primary_provider", lambda: False)
    prompts = []

    def respond(*args, **kwargs):
        prompts.append(kwargs["messages"])
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content="Draft: Book a demo."))])

    monkeypatch.setattr(ceo, "_llm_call", respond)
    alex = object.__new__(CeoAgent)
    alex.company_id = "test-company"
    alex._job = JobFile("Marketing and Sales: enterprise audience, no discounts, CTA Book a demo.")
    alex._orch = lambda **kwargs: None
    alex._task_grounding = lambda task: ""
    alex._select_specialists = lambda task, dept, roster: (
        [{"id": "m1", "name": "Writer", "role": "writer"},
         {"id": "m2", "name": "Designer", "role": "designer"}]
        if dept == "Marketing" else [])
    return alex, prompts


def test_each_department_participates_and_reads_shared_context(monkeypatch):
    alex, prompts = make_session(monkeypatch)
    result, action = alex._coordinate_departments({
        "task": "Create launch drafts", "departments": ["Marketing", "Sales"]})
    assert result["status"] == "complete"
    assert set(action["departments"]) == {"Marketing", "Sales"}
    assert "Sales lead (Sales)" in result["participants"]
    assert len(prompts) == 8  # Three participants, two rounds, synthesis, review.
    for messages in prompts[:-1]:
        context = messages[-1]["content"]
        assert alex._job.request in context
        assert "WHO IS DOING WHAT" in context
        assert "Sales lead" in context
    assert alex._job.request in prompts[-1][-1]["content"]
    assert len([e for e in alex._job.entries() if e["kind"] == "output"]) == 3


@pytest.mark.parametrize("empty_all", [False, True])
def test_unrepresented_department_returns_error_before_model_calls(monkeypatch, empty_all):
    alex, prompts = make_session(monkeypatch, sales_primary=False)
    if empty_all:
        alex._select_specialists = lambda *args: []
    result, action = alex._coordinate_departments({
        "task": "Create launch drafts", "departments": ["Marketing", "Sales"]})
    assert "Sales" in result["error"]
    assert action["type"] == "error"
    assert not prompts


def test_unresolved_department_does_not_run_partial_session(monkeypatch):
    from app.services.company.ephemeral_agent_service import EphemeralAgentService

    alex, prompts = make_session(monkeypatch)
    original = EphemeralAgentService.ensure_department

    def ensure(self, company, name, task, session):
        if name == "Sales":
            raise RuntimeError("lookup failed")
        return original(self, company, name, task, session)

    monkeypatch.setattr(EphemeralAgentService, "ensure_department", ensure)
    result, action = alex._coordinate_departments({
        "task": "Create launch drafts", "departments": ["Marketing", "Sales"]})
    assert "Sales" in result["error"]
    assert action["type"] == "error"
    assert not prompts


def test_silent_department_does_not_claim_complete(monkeypatch):
    alex, prompts = make_session(monkeypatch)

    def respond(*args, **kwargs):
        prompts.append(kwargs["messages"])
        persona = kwargs["messages"][0]["content"]
        body = "" if "Sales lead" in persona else "Marketing draft"
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=body))])

    monkeypatch.setattr("app.agents.ceo.agent._llm_call", respond)
    result, action = alex._coordinate_departments({
        "task": "Create launch drafts", "departments": ["Marketing", "Sales"]})
    assert "Sales" in result["error"]
    assert action["type"] == "error"
    assert len(prompts) == 6  # Each participant speaks twice; synthesis never runs.


def test_synthesis_review_does_not_treat_team_claims_as_source_facts(monkeypatch):
    alex, _ = make_session(monkeypatch)
    prompts = []

    def respond(*args, **kwargs):
        prompts.append(kwargs["messages"])
        text = ("Invented feature" if len(prompts) == 1 else
                '{"unsupported_claims": ["Invented feature"], "corrected_deliverable": "Beacon-QA. Book a demo."}')
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])

    monkeypatch.setattr("app.agents.ceo.agent._llm_call", respond)
    alex._job.deliver("Writer", "Invented feature")
    result = alex._synthesise_cross_dept("Launch", {"Marketing": "Invented feature"},
                                      grounding="Approved price: USD 37")
    assert result == "Beacon-QA. Book a demo."
    review = prompts[-1][-1]["content"]
    sources, proposed = review.split("PROPOSED DRAFT TO CHECK, NOT EVIDENCE:")
    assert "Approved price: USD 37" in sources
    assert "Invented feature" not in sources
    assert "Invented feature" in proposed
