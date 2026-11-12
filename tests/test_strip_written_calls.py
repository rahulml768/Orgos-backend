"""Tool calls a model writes as text at the start of an answer never reach the founder."""

from app.agents.ceo.agent import _strip_written_calls

LEAK = ('{"id":"50bc7075","format":"html"}{"report_id":"50bc7075","format":"txt"}'
        '{"url":"/api/v1/deliverables/50bc7075/cold-email.html"}Here is the cold email Casey wrote.')


def test_leading_calls_are_left_out():
    assert _strip_written_calls(LEAK) == ("Here is the cold email Casey wrote.", False)


def test_an_unfinished_call_waits_for_more():
    assert _strip_written_calls('{"id":"50bc') == ("", True)
    assert _strip_written_calls('{"id":"50bc"}') == ("", True)


def test_prose_and_real_json_are_untouched():
    assert _strip_written_calls("Here is the plan.") == ("Here is the plan.", False)
    big = '{"weeks": [{"week": 1, "tasks": ["a", "b"]}]} is the shape'
    assert _strip_written_calls(big) == (big, False)
