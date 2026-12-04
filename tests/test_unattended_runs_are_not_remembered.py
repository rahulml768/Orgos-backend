"""An unattended run's prompt is the system's words, not the founder's: it is never saved as memory."""
from app.agents.ceo.memory import MemoryMixin


def _agent(tools_override):
    agent = MemoryMixin.__new__(MemoryMixin)
    agent.company_id = "c1"
    saved = []
    agent._memory = type("Mem", (), {"save": lambda self, **kw: saved.append(kw)})()
    agent._reply_is_grounded = lambda response, actions: True
    if tools_override is not None:
        agent._tools_override = tools_override
    return agent, saved


def test_a_founders_message_is_remembered():
    agent, saved = _agent(None)
    agent._save_response_memory("Our launch moved to Friday the 12th.", "Noted.", [])
    assert saved and saved[0]["memory_type"] == "ceo_conversation"


def test_an_unattended_runs_prompt_is_not():
    agent, saved = _agent(frozenset({"pending"}))
    agent._save_response_memory("[PROACTIVE REVIEW - no one asked] PROMISES MADE IN THE MAIL, still open: ...", "Summary.", [])
    assert saved == []
