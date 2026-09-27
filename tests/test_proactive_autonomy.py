"""The unattended review can now finish things - and still cannot reach the outside world.

Before this, the morning pass noticed things for a living and completed none of them. It
could create a task and stop; the task carried no `workflow_run_id`, and BOTH monitoring
paths - the reminder and the AI cover - filtered on exactly that. So a task Alex raised
during his own review sat forever, and nobody was ever even told it was late. The review
was a machine for manufacturing work no one would do.

Letting it delegate fixes that and opens the obvious hole: "the proactive pass cannot send
email" means nothing if the pass may hand the email to a specialist who can. That is the
same capability with one more hop in front of it. So the restriction TRAVELS - and most of
this file is about that, because it is the part that would fail silently.
"""

import pytest

from app.agents.base import EmployeeAgent
from app.agents.ceo.agent import CeoAgent
from app.services.company.proactive_service import (
    AUTONOMOUS_ACTION_TOOLS,
    MAX_AUTONOMOUS_ACTIONS_PER_RUN,
    MAX_DELEGATIONS_PER_RUN,
    SAFE_TOOLS,
)


def _agent(restricted: bool) -> EmployeeAgent:
    a = EmployeeAgent.__new__(EmployeeAgent)
    a.node = {"name": "Blake", "role": "content_writer"}
    a._restricted = restricted
    return a


def _tools(*names):
    return [{"function": {"name": n}} for n in names]


# ── The pass can now finish things ───────────────────────────────────────────

def test_the_review_can_hand_work_to_whoever_does_it():
    """A review that can only write tasks about work is a review that finishes nothing."""
    assert "delegate_to_specialist" in SAFE_TOOLS
    assert "delegate_to_department" in SAFE_TOOLS


def test_it_still_cannot_reach_the_outside_world_itself():
    for forbidden in ("prepare_tool_action", "start_workflow", "propose_workflow",
                      "schedule_event", "use_playbook", "resolve_open_question"):
        assert forbidden not in SAFE_TOOLS


# ── The restriction travels, or it is theatre ────────────────────────────────

def test_a_delegated_specialist_loses_its_outward_tools():
    kept = _agent(True)._apply_restriction(
        _tools("web_search", "write_deliverable", "send_email", "publish_post", "recall"))
    names = [t["function"]["name"] for t in kept]

    assert "send_email" not in names and "publish_post" not in names
    # …but it can still do real work. A specialist with nothing left would make
    # delegation pointless rather than safe.
    assert names == ["web_search", "write_deliverable", "recall"]


def test_an_ordinary_run_is_untouched():
    """This must cost nothing when a human asked for the work."""
    given = _tools("web_search", "send_email", "publish_post")
    assert _agent(False)._apply_restriction(given) == given


def test_the_restriction_survives_a_second_hop():
    """A boundary that stops at the first handoff is not a boundary - the restricted
    caller would simply delegate the forbidden thing one level deeper."""
    import inspect
    src = inspect.getsource(EmployeeAgent._delegate_to_child) \
        if hasattr(EmployeeAgent, "_delegate_to_child") else ""
    if not src:
        # The sub-agent is built inline; assert on the module instead.
        src = inspect.getsource(EmployeeAgent)
    assert "sub._restricted = getattr(self, \"_restricted\", False)" in src


def test_alex_marks_a_delegated_agent_restricted_only_when_he_is():
    import inspect

    from app.agents.ceo.delegation import DelegationMixin

    # Both delegate paths must mark the sub-agent restricted. They moved into the
    # delegation mixin when CeoAgent was split, so read the class that now holds them -
    # inspect.getsource(CeoAgent) shows only what is still defined on CeoAgent itself,
    # not what it inherits, which is why this silently found zero.
    src = inspect.getsource(DelegationMixin)
    assert src.count(
        '_restricted = (getattr(self, "_tools_override", None) is not None') == 2
    assert src.count('or getattr(self, "_chat_readonly", False)') == 2


def test_offering_is_not_enough_running_is_blocked_too():
    """A model can emit a call for a tool it was never shown - carried over from earlier
    context, or simply invented. Without the execution check it would land in the handler
    and take effect."""
    import inspect
    src = inspect.getsource(EmployeeAgent._execute)
    assert "_restricted_tool_allowed" in src
    assert "not permitted" in src


def test_outward_tools_are_matched_by_name_not_by_an_allowlist():
    """A specialist's toolset is assembled per role and grows. An allowlist would silently
    drop new RESEARCH tools; a fragment list has to catch new PUBLISHING ones. Wrong in the
    safe direction either way."""
    frags = EmployeeAgent._OUTBOUND_FRAGMENTS
    for expected in ("publish", "send", "email", "ads", "campaign"):
        assert expected in frags


# ── How much one unattended pass may start ───────────────────────────────────

def test_a_cap_exists_and_is_small():
    """Nobody is watching. A pass that fanned out five specialists would spend real money
    and leave a founder with a pile of deliverables they never asked for."""
    assert 0 < MAX_DELEGATIONS_PER_RUN <= 3
    assert MAX_AUTONOMOUS_ACTIONS_PER_RUN == 1


def test_one_shared_cap_covers_writes_and_delegation():
    """One write followed by one delegation is two actions, not one of each kind."""
    agent = CeoAgent.__new__(CeoAgent)
    agent._tools_override = SAFE_TOOLS
    agent._max_delegations = 1
    agent._max_autonomous_actions = MAX_AUTONOMOUS_ACTIONS_PER_RUN
    agent._autonomous_action_tools = AUTONOMOUS_ACTION_TOOLS
    agent.company_id = "c1"

    writes, delegations = [], []
    agent._write_deliverable = lambda args: (  # type: ignore
        writes.append(args) or ({"success": True}, {"type": "deliverable_created"})
    )
    agent._delegate_to_specialist = lambda args: (  # type: ignore
        delegations.append(args) or ({}, {"type": "department_delegated"})
    )

    agent._dispatch_tool("write_deliverable", {"title": "Plan", "markdown": "Grounded"})
    result, action = agent._dispatch_tool(
        "delegate_to_specialist", {"department": "M", "role": "r", "task": "draft"})

    assert len(writes) == 1
    assert not delegations
    assert result.get("autonomous_action_cap_reached") is True
    assert action.get("message") == "autonomous action cap reached"


def test_the_cap_is_enforced_in_code_not_asked_for_in_the_prompt():
    """"Don't start too much" is the kind of instruction a model honours on the cheap runs
    and forgets on the expensive one."""
    agent = CeoAgent.__new__(CeoAgent)
    agent._tools_override = SAFE_TOOLS
    agent._max_delegations = 2
    agent.company_id = "c1"

    calls = []
    agent._delegate_to_specialist = lambda args: (calls.append(args) or ({}, {"type": "ok"}))

    args = {"department": "Marketing", "role": "content_writer", "task": "draft"}
    for _ in range(4):
        agent._dispatch_tool("delegate_to_specialist", dict(args))

    assert len(calls) == 2, "the third and fourth delegation should have been refused"


def test_hitting_the_cap_tells_it_what_to_do_instead():
    agent = CeoAgent.__new__(CeoAgent)
    agent._tools_override = SAFE_TOOLS
    agent._max_delegations = 1
    agent.company_id = "c1"
    agent._delegate_to_specialist = lambda args: ({}, {"type": "ok"})

    agent._dispatch_tool("delegate_to_specialist", {"department": "M", "role": "r", "task": "t"})
    result, _ = agent._dispatch_tool(
        "delegate_to_specialist", {"department": "M", "role": "r", "task": "t"})

    assert result.get("delegation_cap_reached") is True
    # The refusal names the section the model should use instead, so it has to track what
    # that section is actually called - a stale name here sends it to a heading the prompt
    # no longer defines, which is how a capped delegation quietly becomes a dropped one.
    assert "What needs you" in result["error"]


def test_an_ordinary_chat_has_no_cap():
    """A founder who asks for five things gets five things."""
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "c1"
    calls = []
    agent._delegate_to_specialist = lambda args: (calls.append(args) or ({}, {"type": "ok"}))

    for _ in range(4):
        agent._dispatch_tool(
            "delegate_to_specialist", {"department": "M", "role": "r", "task": "t"})

    assert len(calls) == 4


# ── The orphan-task gap that started this ────────────────────────────────────

def test_a_standalone_task_now_gets_chased():
    """The reminder pass read `get_open_workflow_tasks`, which filters on
    `workflow_run_id is not null` - and a task Alex creates carries none. So the review's
    own tasks were the one kind nobody was ever reminded about."""
    import inspect
    from app.services.company.monitoring_service import MonitoringService
    src = inspect.getsource(MonitoringService._remind_overdue_human_tasks)

    assert "get_open_assigned_tasks" in src
    assert "get_open_workflow_tasks" not in src


def test_auto_cover_stays_workflow_only():
    """Reminding someone is reversible. An AI silently finishing their task is a bigger
    step, and belongs to a blocked run rather than to every loose to-do."""
    import inspect
    from app.services.company.monitoring_service import MonitoringService
    src = inspect.getsource(MonitoringService._cover_stalled_human_tasks)
    assert "get_open_workflow_tasks" in src


def test_the_prompt_says_a_task_nobody_asked_for_is_worse_than_none():
    from app.services.company.proactive_service import _REVIEW_PROMPT
    assert "worse than no task" in _REVIEW_PROMPT
    assert "Proposing costs them a glance" in _REVIEW_PROMPT


def test_the_prompt_says_delegate_the_draft_never_the_delivery():
    from app.services.company.proactive_service import _REVIEW_PROMPT
    assert "delegate the DRAFT, never the delivery" in _REVIEW_PROMPT
    # Case-insensitive: the sentence gets reworded and re-emphasised as the prompt is
    # tuned, and pinning its capitalisation makes a passing test fail on a rewrite that
    # kept the rule exactly intact.
    assert "inherits your limits" in _REVIEW_PROMPT.lower()


def test_restricted_execution_cannot_emit_extra_slack_updates():
    """The daily digest is the outbound update; internal handlers cannot leak another."""
    import inspect

    from app.agents.ceo.delegation import DelegationMixin

    update_kr = inspect.getsource(CeoAgent._update_key_result)
    delegation = inspect.getsource(DelegationMixin)
    assert 'getattr(self, "_tools_override", None) is None' in update_kr
    assert delegation.count('getattr(self, "_tools_override", None) is None') >= 2
