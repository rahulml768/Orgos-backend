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


# ── Asked only when the work is unclear: an address the founder typed is never the mystery ──

def test_an_address_the_founder_typed_is_not_a_reason_to_ask():
    # Measured: a transition post with both addresses given was held one run in three to ask
    # about the two addresses - the facts the post was about.
    d = _decide({"action": "delegate", "department": "Marketing", "role": "social_media_manager",
                 "meaning": "clear",
                 "unplaced": ["oldproject.com", "https://ourco.example/", "www.ourco.example/page"]})
    assert d.action == "delegate"


def test_a_real_unknown_next_to_an_address_is_still_asked_about():
    d = _decide({"action": "delegate", "department": "Marketing", "role": "social_media_manager",
                 "meaning": "clear", "unplaced": ["oldproject.com", "the thing"]})
    assert d.action == "ask_meaning" and d.unplaced == ["the thing"]


def test_the_router_is_told_an_address_is_placed():
    import inspect
    assert "a web address they typed" in inspect.getsource(IntentRouter)


# ── What to make: asked only when nothing says it, never about how ─────────────────────────

def _held(decision, message, said):
    """The what-check on a decision, with the small question's answer stubbed."""
    from app.agents.intent_router import RouteDecision
    r = IntentRouter()
    calls = []
    r._llm_json = lambda prompt, **k: calls.append(prompt) or said
    return r._held_for_what(RouteDecision(**decision), message, []), calls


def test_a_message_that_does_not_say_what_to_make_is_asked_about():
    d, _ = _held({"action": "delegate", "department": "Marketing"},
                 "do the thing for the launch",
                 {"says_what": False, "vague": "do the thing for the launch"})
    assert d.action == "ask_meaning" and d.what_missing
    nudge = d.nudge()
    assert "what should be made" in nudge and '"do the thing for the launch"' in nudge
    assert "Never ask about tone, links, channels or dates" in nudge


def test_who_is_not_asked_before_what():
    d, _ = _held({"action": "ask_owner", "options": ["Marketing", "Sales"]},
                 "something for the launch", {"says_what": False, "vague": "something"})
    assert d.action == "ask_meaning" and d.what_missing


def test_a_request_that_says_what_is_never_held_for_details():
    d, _ = _held({"action": "delegate", "department": "Marketing", "role": "social_media_manager"},
                 "write a transition post", {"says_what": True, "vague": ""})
    assert d.action == "delegate"


def test_unclear_with_nothing_quoted_is_not_a_question():
    d, _ = _held({"action": "propose_workflow", "department": "Marketing"},
                 "plan our marketing for next week", {"says_what": False, "vague": ""})
    assert d.action == "propose_workflow"


def test_a_long_request_and_a_chat_turn_are_never_checked():
    long_msg = "please write a launch post for our new feature with the image and the link to it"
    d, calls = _held({"action": "delegate", "department": "Marketing"}, long_msg,
                     {"says_what": False, "vague": "x"})
    assert d.action == "delegate" and not calls
    d, calls = _held({"action": "chat"}, "do it", {"says_what": False, "vague": "it"})
    assert d.action == "chat" and not calls


def test_the_main_router_call_carries_no_what_field():
    # As a field of the main call it pulled "email our investor the update" away from Alex.
    import inspect
    assert '"deliverable": "..."' not in inspect.getsource(IntentRouter)


def test_the_companys_own_name_is_never_a_mystery():
    # Measured: "introduce <us> on our page" was held one run in eight to ask what <us> meant.
    r = IntentRouter()
    r._own_names = ["Our Co", "ourco.example"]
    d = r._decision_from({"action": "delegate", "department": "Marketing",
                          "role": "social_media_manager", "meaning": "clear",
                          "unplaced": ["Our Co"]}, DEPTS)
    assert d.action == "delegate"
