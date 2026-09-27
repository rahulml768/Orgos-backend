from app.agents.ceo.agent import _strip_leading_machine_json as strip


def test_leaked_tool_calls_before_report_are_removed():
    raw = ('{"scope":"task_overview","_why":"Get current tasks for weekly review"}{"tasks": [], "total": 0}'
           '{"scope":"okrs","_why":"Get current OKRs for weekly review"}{"objectives": [], "total": 0, "status": "active"}'
           '1. Company summary\n\nZavorik’s week was quiet.')
    assert strip(raw) == '1. Company summary\n\nZavorik’s week was quiet.'


def test_plain_prose_is_untouched():
    assert strip('Here is your weekly review.') == 'Here is your weekly review.'


def test_json_inside_the_report_is_kept():
    text = 'Payload sent:\n{"a": 1}\nDone.'
    assert strip(text) == text


def test_brace_that_is_not_json_is_kept():
    text = '{draft} Subject line options below.'
    assert strip(text) == text
