"""An agent's onboarding is shown to the founder, said back by the agent, and corrected in a
sentence - and a correction is read into every run of that agent, ahead of its memory.

Every agent had a brief, a company, tools and (in planning departments) its week's work, but
none of it was in front of the founder and nothing asked the agent what it had made of it. A
wrong reading surfaced only as wrong work.
"""
from types import SimpleNamespace

import app.services.company.agent_onboarding as ob

CO, OTHER = "co", "other-co"
QUINN = {"id": "q1", "name": "Quinn", "role": "social_media_manager", "department_id": "d1",
         "parent_id": "t1", "field": "Organic social",
         "system_prompt": "You are Quinn, the Social Media Manager. You own organic social on "
                          "LinkedIn and X.", "tools": ["linkedin", "twitter"]}


class Agents:
    def get_node(self, agent_id):
        return {"q1": QUINN, "t1": {"id": "t1", "name": "Taylor"}}.get(agent_id)

    def get_department(self, department_id):
        return {"id": "d1", "name": "Marketing", "company_id": CO}

    def get_company(self, company_id):
        return {"name": "Our Co", "description": "", "knowledge": "- Sells AI employees."}


def _wire(monkeypatch, *, directions=(), confirmed=(), week=None, readback=None, saved=None):
    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository", Agents)
    rows = {ob.FOUNDER_DIRECTION: list(directions), ob.CONFIRMED: list(confirmed)}
    monkeypatch.setattr(ob, "_rows_of", lambda co, agent, kind, limit=20: rows.get(kind, [])[:limit])
    monkeypatch.setattr(ob, "_week", lambda co, dept, role: week or {"mission": "", "items": []})
    monkeypatch.setattr(ob, "_tools", lambda co, tools: [{"provider": t, "connected": t == "twitter"}
                                                         for t in tools])
    seen = {}

    def fake_readback(co, pieces, refresh=False):
        seen.update(pieces=pieces, refresh=refresh)
        return readback or {"understood": ["I run organic social for Our Co."], "questions": []}
    monkeypatch.setattr(ob, "_readback", fake_readback)
    if saved is not None:
        monkeypatch.setattr(ob, "_save", lambda co, agent, kind, text: saved.append((kind, text)))
    return seen


def test_the_card_shows_what_the_agent_was_given_and_what_it_understood(monkeypatch):
    week = {"mission": "Ship the X series.", "items": [{"day": "2026-12-08", "what": "3 X posts",
                                                         "done_when": "drafts ready"}]}
    seen = _wire(monkeypatch, week=week)
    card = ob.card(CO, "q1")
    assert card["agent"]["name"] == "Quinn" and card["department"] == "Marketing"
    assert card["director"] == "Taylor"
    # The brief past the line that only names them.
    assert card["job"] == "You own organic social on LinkedIn and X."
    # No founder description: what was read off the site stands in for it.
    assert card["company"]["what"] == "- Sells AI employees."
    assert card["tools"] == [{"provider": "linkedin", "connected": False},
                             {"provider": "twitter", "connected": True}]
    assert card["week"] == week and card["readback"]["understood"]
    assert card["confirmed_at"] is None and seen["refresh"] is False


def test_another_company_s_agent_is_not_shown(monkeypatch):
    _wire(monkeypatch)
    assert ob.card(OTHER, "q1") is None and ob.confirm(OTHER, "q1") is None
    assert ob.correct(OTHER, "q1", "x") is None


def test_a_correction_is_saved_as_a_standing_direction_and_read_back_again(monkeypatch):
    saved = []
    seen = _wire(monkeypatch, saved=saved)
    ob.correct(CO, "q1", "  Our buyers are   agency founders, not enterprises. ")
    assert saved == [(ob.FOUNDER_DIRECTION, "Our buyers are agency founders, not enterprises.")]
    assert seen["refresh"] is True
    assert ob.correct(CO, "q1", "   ") is None


def test_a_confirmation_stops_counting_once_a_newer_direction_changes_the_job(monkeypatch):
    _wire(monkeypatch, confirmed=[{"created_at": "2026-12-09T10:00:00"}],
          directions=[{"id": "d", "content": "No emojis.", "created_at": "2026-12-08T10:00:00"}])
    assert ob.card(CO, "q1")["confirmed_at"] == "2026-12-09T10:00:00"
    _wire(monkeypatch, confirmed=[{"created_at": "2026-12-09T10:00:00"}],
          directions=[{"id": "d", "content": "No emojis.", "created_at": "2026-12-10T10:00:00"}])
    assert ob.card(CO, "q1")["confirmed_at"] is None


def test_the_founder_s_directions_lead_the_agent_s_context_and_win(monkeypatch):
    rows = [{"id": "2", "content": "Never post on weekends.", "created_at": "b"},
            {"id": "1", "content": "Our buyers are agency founders.", "created_at": "a"}]
    monkeypatch.setattr(ob, "_rows_of", lambda co, agent, kind, limit=20: rows)
    block = ob.directions_block(CO, "q1")
    assert block.startswith("WHAT THE FOUNDER TOLD YOU ABOUT YOUR JOB")
    assert "this wins" in block
    # Oldest first: the order they were said in.
    assert block.index("agency founders") < block.index("weekends")
    monkeypatch.setattr(ob, "_rows_of", lambda *a, **k: [])
    assert ob.directions_block(CO, "q1") == ""


def test_every_run_reads_the_directions_ahead_of_its_memory(monkeypatch):
    from app.agents.base import EmployeeAgent
    agent = EmployeeAgent.__new__(EmployeeAgent)
    agent.node = {"id": "q1", "department_id": "d1"}
    agent.company_id = CO
    agent._memory = SimpleNamespace(search=lambda *a, **k: [],
                                    get_department_memory=lambda *a, **k: [],
                                    get_agent_memory=lambda *a, **k: [{"content": "Wrote 3 posts."}])
    monkeypatch.setattr("app.services.memory.learning_service.LearningService.get_agent_context",
                        lambda self, *a, **k: "")
    monkeypatch.setattr(ob, "directions_block", lambda co, agent_id: "WHAT THE FOUNDER TOLD YOU: x")
    text = agent._load_memory("write a post")
    assert text.startswith("WHAT THE FOUNDER TOLD YOU: x")
    assert text.index("WHAT THE FOUNDER") < text.index("MEMORY (context only")
    # With no memory at all, the directions still reach the run.
    agent._memory = SimpleNamespace(search=lambda *a, **k: [],
                                    get_department_memory=lambda *a, **k: [],
                                    get_agent_memory=lambda *a, **k: [])
    assert agent._load_memory("write a post") == "WHAT THE FOUNDER TOLD YOU: x"


def test_directions_and_confirmations_never_take_a_past_work_slot():
    import inspect
    from app.repositories.memory_repository import MemoryRepository
    src = inspect.getsource(MemoryRepository.get_agent_memory)
    assert "NOT_PAST_WORK" in src and set(ob.NOT_PAST_WORK) == {ob.FOUNDER_DIRECTION, ob.CONFIRMED}
