"""One decision per tool, the variant as an argument.

Measured over 996 real assistant turns: 41 of 64 tools had never been called once, 45% of
turns used no tool at all, and 295 fell back to delegation. The tools that lost out were
mostly near-duplicates - five separate ways to ask "what is pending", four to say
"remember this" - so every turn asked the model to choose between options that differ by
an argument, and it stopped choosing.

These tests hold the front door to its contract: the model's call must land on exactly the
handler it used to, with the arguments that handler already expects.
"""

from __future__ import annotations

import pytest

from app.agents.ceo.agent import CeoAgent, TOOLS, _FAMILY_MEMBERS, _HANDLER_TOOLS

OFFERED = {t["function"]["name"] for t in TOOLS}


def _agent() -> CeoAgent:
    return CeoAgent.__new__(CeoAgent)


@pytest.mark.parametrize("call,expected", [
    (("pending", {"scope": "tasks", "status": "overdue"}), ("get_tasks", {"status": "overdue"})),
    (("pending", {"scope": "approvals"}), ("get_approvals", {})),
    (("pending", {"scope": "okrs"}), ("get_okrs", {})),
    (("pending", {"scope": "commitments"}), ("get_commitments", {})),
    (("pending", {"scope": "replies"}), ("awaiting_replies", {})),
    (("pending", {}), ("task_overview", {})),
    (("remember", {"kind": "commitment", "content": "send the deck", "owner": "alex"}),
     ("track_commitment", {"description": "send the deck", "owner": "alex"})),
    (("remember", {"kind": "suggestion", "content": "run a webinar"}),
     ("record_suggestion", {"suggestion": "run a webinar"})),
    (("remember", {"kind": "learning", "content": "no emojis"}),
     ("remember_preference", {"content": "no emojis", "kind": "learning"})),
    (("recall", {"kind": "timeline", "query": "Mindra pricing", "window_days": 90}),
     ("recall_timeline", {"query": "Mindra pricing", "window_days": 90})),
    (("recall", {"kind": "conversations", "query": "the plan we made"}),
     ("recall_conversations", {"query": "the plan we made"})),
    (("resolve", {"kind": "question", "id": "q1", "note": "Mindra and Paperline"}),
     ("resolve_open_question", {"question_id": "q1", "answer": "Mindra and Paperline"})),
    (("resolve", {"kind": "commitment", "id": "c1", "outcome": "cancelled"}),
     ("resolve_commitment", {"commitment_id": "c1", "status": "cancelled"})),
    (("resolve", {"kind": "meeting_time", "id": "h1", "outcome": "rejected"}),
     ("resolve_meeting_hold", {"request_id": "h1", "outcome": "rejected"})),
    (("social_replies", {"action": "send", "id": "i1", "content": "thanks!"}),
     ("social_send_reply", {"interaction_id": "i1", "reply": "thanks!"})),
    (("dynamic_team", {"action": "discard", "id": "s1"}),
     ("discard_dynamic_team", {"session_id": "s1"})),
])
def test_a_family_call_lands_on_the_handler_it_stands_for(call, expected):
    assert _agent()._expand_family_call(*call) == expected


def test_a_decision_keeps_its_headline_and_reasoning():
    name, args = _agent()._expand_family_call(
        "remember", {"kind": "decision", "subject": "Pricing", "content": "flat 20k retainer",
                     "rationale": "tiers confused buyers"})
    assert name == "record_decision"
    assert args == {"summary": "Pricing", "decision": "flat 20k retainer",
                    "rationale": "tiers confused buyers"}


def test_an_unknown_variant_falls_back_instead_of_failing():
    """A typo'd scope is not a new capability - and the default is what such a call meant."""
    name, _ = _agent()._expand_family_call("pending", {"scope": "everything"})
    assert name == "task_overview"


@pytest.mark.parametrize("call,expected", [
    (("analyze", {"kind": "competitor", "name": "Mindra"}),
     ("analyze_competitor", {"name": "Mindra"})),
    (("workflow", {"action": "start", "department": "Marketing", "workflow_slug": "x"}),
     ("start_workflow", {"department": "Marketing", "workflow_slug": "x"})),
    (("okr", {"action": "update", "kr_id": "k1", "current_value": 32}),
     ("update_key_result", {"kr_id": "k1", "current_value": 32})),
    (("task", {"action": "update", "task_id": "t1", "status": "completed"}),
     ("update_task_status", {"task_id": "t1", "status": "completed"})),
    (("report", {"source": "search_console", "days": 30}),
     ("search_console_report", {"days": 30})),
])
def test_a_passthrough_family_only_removes_the_selector(call, expected):
    assert _agent()._expand_family_call(*call) == expected


@pytest.mark.parametrize("call,kept", [
    (("initiative", {"action": "update", "step_id": "s1", "status": "blocked",
                     "note": "waiting on counsel"}), "note"),
    (("initiative", {"action": "start", "name": "Launch",
                     "outcome": "50 signups"}), "outcome"),
])
def test_passthrough_never_eats_an_argument_that_looks_generic(call, kept):
    """`note` and `outcome` are real fields of the initiative handlers and also the
    generic names the translating families use - popping them here would silently drop
    why a step is blocked, or what the initiative is even reaching for."""
    _, args = _agent()._expand_family_call(*call)
    assert kept in args


def test_a_non_family_tool_passes_through_untouched():
    assert _agent()._expand_family_call("web_search", {"query": "x"}) == ("web_search", {"query": "x"})


# ── the menu itself ───────────────────────────────────────────────────────────

def test_merged_tools_are_no_longer_offered_directly():
    assert not (_FAMILY_MEMBERS & OFFERED)


def test_every_family_target_is_a_real_handler_tool():
    """A family pointing at a name no handler answers to would fail at the last moment,
    in front of the founder."""
    handlers = {t["function"]["name"] for t in _HANDLER_TOOLS}
    for family in CeoAgent._FAMILIES.values():
        for target in family["targets"].values():
            assert target in handlers, f"{target} is not a handler tool"
        assert family["default"] in family["targets"]


def test_the_families_are_offered():
    assert set(CeoAgent._FAMILIES) <= OFFERED


def test_the_menu_actually_got_shorter():
    assert len(OFFERED) < len(_HANDLER_TOOLS)
