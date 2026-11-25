"""A specialist stopped once to finish its plan never loses the work it had already written.

Measured on Noa (marketing analyst): the planner named only `clarify`, Noa wrote the whole
tracking plan instead, the plan-shortfall nudge made it call a tool, and the turn ended on
"The tracking plan is fully detailed above" - which was stored as the deliverable.
No live LLM - the one judgement call is stubbed.
"""

from __future__ import annotations

from types import SimpleNamespace

import app.agents.base as base
from app.agents.base import EmployeeAgent

PLAN = ("## Tracking plan\n| Event | Trigger | Parameters |\n|---|---|---|\n"
        "| page_view | every page | page_path |\n| demo_request | form submit | source |\n" * 4)
NOTE = "The tracking plan is fully detailed above; no additional clarification is required."


class _Agent(EmployeeAgent):
    def __init__(self, plan=None, called=()):
        self.node = {"role": "marketing_analyst", "name": "Noa"}
        self.company_id = "c1"
        self._plan = list(plan or [])
        self._call_cache = {f"{n}|x": {} for n in called}
        self._asked_before_acting = False
        self._job = None


def _reply(text):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


# ── a question back to a person is never an owed step ─────────────────────────

def test_a_plan_of_only_asking_owes_nothing():
    assert _Agent(plan=["clarify"])._plan_shortfall() == []


def test_asking_is_dropped_but_real_steps_are_still_owed():
    agent = _Agent(plan=["clarify", "consult_teammate", "traffic_report"])
    assert agent._plan_shortfall() == ["traffic_report"]
    assert _Agent(plan=["clarify", "traffic_report"], called=["traffic_report"])._plan_shortfall() == []


def test_the_ask_is_not_refused_for_being_its_own_unrun_step():
    agent = _Agent(plan=["clarify"])
    agent._dispatch_call = lambda name, args, d: ({"asked": True}, {"type": "clarify"})
    result, _ = agent._execute("clarify", {"question": "Which events matter most?"}, [])
    assert result == {"asked": True}


def test_the_ask_still_waits_while_a_real_step_is_unrun():
    agent = _Agent(plan=["traffic_report", "clarify"])
    agent._dispatch_call = lambda *a: (_ for _ in ()).throw(AssertionError("should be deferred"))
    result, action = agent._execute("clarify", {"question": "Send me a CSV?"}, [])
    assert result["not_yet"] is True and result["unrun_plan"] == ["traffic_report"]


# ── what is delivered after the nudge ─────────────────────────────────────────

def test_a_note_about_the_work_keeps_the_work(monkeypatch):
    monkeypatch.setattr(base, "llm", lambda *a, **k: _reply('{"second_message": "needs_first"}'))
    out = _Agent()._settle_after_nudge("Set up a tracking plan", PLAN, NOTE)
    assert out.startswith(PLAN.strip()) and out.endswith(NOTE)


def test_a_complete_revision_replaces_the_draft(monkeypatch):
    revised = "Preflight failed: no conversion action exists, so nothing was launched."
    monkeypatch.setattr(base, "llm", lambda *a, **k: _reply('{"second_message": "stands_alone"}'))
    assert _Agent()._settle_after_nudge("Launch the campaign", PLAN, revised) == revised


def test_when_the_judgement_fails_nothing_is_dropped(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("provider down")
    monkeypatch.setattr(base, "llm", boom)
    out = _Agent()._settle_after_nudge("Set up a tracking plan", PLAN, NOTE)
    assert PLAN.strip() in out and NOTE in out
    monkeypatch.setattr(base, "llm", lambda *a, **k: _reply("not json at all"))
    assert PLAN.strip() in _Agent()._settle_after_nudge("Set up a tracking plan", PLAN, NOTE)


def test_no_judgement_is_spent_when_there_is_nothing_to_choose(monkeypatch):
    monkeypatch.setattr(base, "llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no call")))
    agent = _Agent()
    assert agent._settle_after_nudge("t", PLAN, "") == PLAN.strip()
    assert agent._settle_after_nudge("t", "", NOTE) == NOTE
    assert agent._settle_after_nudge("t", PLAN, PLAN) == PLAN.strip()


def test_the_nudge_tells_the_model_the_reader_never_saw_its_draft():
    src = open(base.__file__, encoding="utf-8").read()
    assert "never point to 'above'" in src
    assert "self._draft_before_nudge = text" in src
    assert "self._settle_after_nudge(task, self._draft_before_nudge, final)" in src
