"""A reply that opens with a printed tool call keeps only the prose after it."""
from app.agents.ceo.agent import _without_machine_json


def test_printed_tool_call_and_result_are_dropped_and_the_answer_kept():
    leaked = ('{"kind":"memory","query":"draft","_why":"find it"}{"results": [], "count": 0}'
              'Could you share the draft you want improved?')
    assert _without_machine_json(leaked) == "Could you share the draft you want improved?"


def test_json_only_text_leaves_nothing():
    assert _without_machine_json('{"a": 1}\n[1, 2]') == ""


def test_prose_and_bracketed_prose_are_untouched():
    assert _without_machine_json("Here is the plan.") == "Here is the plan."
    assert _without_machine_json("[Draft] We are live") == "[Draft] We are live"
