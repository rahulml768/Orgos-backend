"""A message that reads two ways - leading to different work - is asked about, not guessed.

Measured: "one post for transition", typed fast as "on epost form trsnaiition", was briefed
to the social media manager as an "e-post form" profile change. The specialist then filled the
gaps with an invented handle and a URL that does not exist.
"""

from app.agents.intent_router import IntentRouter

DEPTS = ["Marketing", "Sales"]


def _decide(data):
    return IntentRouter()._decision_from(data, DEPTS)


def test_two_readings_become_one_question_before_anyone_is_briefed():
    d = _decide({"action": "delegate", "department": "Marketing", "role": "social_media_manager",
                 "meaning": "two_readings",
                 "readings": ["ek announcement post likhna", "X profile settings badalna"]})
    assert d.action == "ask_meaning" and d.asks_the_owner and not d.force_first_tool
    assert d.options == ["ek announcement post likhna", "X profile settings badalna"]
    nudge = d.nudge()
    assert "ek announcement post likhna" in nudge and "X profile settings badalna" in nudge
    assert "do NOT guess" in nudge and "Do NOT delegate" in nudge


def test_a_clear_message_routes_as_before():
    d = _decide({"action": "delegate", "department": "Marketing", "role": "social_media_manager",
                 "meaning": "clear", "readings": None})
    assert d.action == "delegate"


def test_one_reading_is_not_a_question():
    d = _decide({"action": "delegate", "department": "Marketing", "role": "social_media_manager",
                 "meaning": "two_readings", "readings": ["only one"]})
    assert d.action == "delegate"


def test_the_router_is_told_to_read_typos_for_meaning():
    import inspect
    src = inspect.getsource(IntentRouter)
    assert '"meaning": "clear"|"two_readings"' in src
    assert "far more likely a typo than a new thing" in src
    assert "\"meant\": \"...\"" in src and "\"unplaced\": [" in src


def test_work_that_hinges_on_an_unplaced_word_is_asked_about():
    d = _decide({"action": "delegate", "department": "Marketing", "role": "social_media_manager",
                 "meaning": "clear", "unplaced": ["epost form"]})
    assert d.action == "ask_meaning" and d.unplaced == ["epost form"]
    assert '"epost form"' in d.nudge() and "Do NOT delegate" in d.nudge()


def test_a_chat_turn_with_an_odd_word_is_answered_not_interrogated():
    d = _decide({"action": "chat", "meaning": "clear", "unplaced": ["zorbleflux"]})
    assert d.action == "chat"
