"""Earning the right to send without asking.

The founder re-reads the same meeting confirmation every week and approves it again. The
fifth time, only a name and a time have changed. Asking again is not caution, it is the
product failing to notice something it has been shown four times.

The whole design turns on ONE distinction, and every test below defends it:

  auto-sending a CATEGORY ("meeting confirmations") is unbounded - an LLM writes new prose
  each time, under a heading approved once.
  auto-sending a PLAYBOOK is bounded - the founder approved the exact sentence, and only
  the variables move.

So automation attaches to a playbook and to nothing else, and it is earned from what was
actually approved rather than inferred by anything deciding what looks routine. A
classifier is wrong sometimes, and the two ways of being wrong do not cost the same: a
false "needs approval" costs a click, a false "routine" sends an investor an email nobody
read.
"""

import pytest

from app.agents.ceo.agent import _HANDLER_TOOLS, build_system_prompt
from app.services.workflow import playbook_text as text
from app.utils.action_permissions import is_action_blocked, is_action_pre_approved


def _tool(name):
    return next(t["function"] for t in _HANDLER_TOOLS if t["function"]["name"] == name)


# ── The setting that did nothing ─────────────────────────────────────────────

def _row(permission):
    return {"config": {"action_permissions": {"gmail-send-email": permission}}}


def test_allow_now_actually_means_allow():
    """"allow" was valid, stored, and shown in the UI from the start - and nothing ever
    read it. Only "remove" was checked, so an action set to Allow behaved exactly like
    Ask: the founder switched something on and the product ignored it."""
    assert is_action_pre_approved(_row("allow"), "gmail-send-email") is True


def test_ask_is_still_the_default():
    assert is_action_pre_approved(_row("ask"), "gmail-send-email") is False
    assert is_action_pre_approved({"config": {}}, "gmail-send-email") is False
    assert is_action_pre_approved(None, "gmail-send-email") is False


def test_never_still_blocks_and_is_not_pre_approved():
    assert is_action_blocked(_row("remove"), "gmail-send-email") is True
    assert is_action_pre_approved(_row("remove"), "gmail-send-email") is False


# ── Recognising the same wording ─────────────────────────────────────────────

CONFIRM_A = "Hi Dana, confirming our meeting on 2026-08-07 at 3pm. Agenda: pricing."
CONFIRM_B = "Hi Adam, confirming our meeting on 2026-09-02 at 11:30 AM. Agenda: pricing."
CANCEL = "Hi Dana, unfortunately I need to cancel Thursday. Sorry for the trouble."


def test_the_same_message_to_a_different_person_on_a_different_day_is_the_same_message():
    """What makes "you've approved this five times" a claim about the WORDING rather than
    about the topic."""
    assert text.is_same_shape(text.skeleton(CONFIRM_A), text.skeleton(CONFIRM_B)) is True


def test_a_different_message_about_the_same_subject_is_not():
    """Both are about a meeting with Dana. Grouping them would offer to automate a
    cancellation because a confirmation was approved three times."""
    assert text.is_same_shape(text.skeleton(CONFIRM_A), text.skeleton(CANCEL)) is False


def test_the_parts_that_always_move_are_stripped_not_the_words():
    sk = text.skeleton(CONFIRM_A)
    assert "«date»" in sk and "«time»" in sk
    assert "confirming our meeting" in sk        # the wording itself survives
    assert "2026-08-07" not in sk


def test_recipients_are_not_part_of_the_wording():
    """Who it went to is precisely the part that varies."""
    a = text.message_skeleton({"to": "dana@x.com", "subject": "Hi", "body": "Same words"})
    b = text.message_skeleton({"to": "adam@y.com", "subject": "Hi", "body": "Same words"})
    assert a == b


def test_matching_is_by_shape_not_by_a_word_list():
    """A detector built from a vocabulary is wrong in both directions forever - the lesson
    the placeholder gate already learned. Asserted on the PATTERNS, not on the prose:
    the comments explain the design with words like "confirmation" and should."""
    for pattern, marker in text._MOVING_PARTS:
        assert marker.startswith("«"), "a marker should name a KIND, not a word"
        # Every pattern matches a shape - digits, punctuation, character classes - never
        # a literal topic word.
        for word in ("meeting", "invoice", "reminder", "thank", "confirm"):
            assert word not in pattern.pattern.lower(), \
                f"topic vocabulary crept into the matcher: {word}"


# ── Filling a playbook ───────────────────────────────────────────────────────

def test_variables_are_filled_from_real_values():
    filled, missing = text.fill("Hi {{name}}, see you {{time}}.",
                                {"name": "Dana", "time": "3pm"})
    assert filled == "Hi Dana, see you 3pm."
    assert missing == []


def test_a_missing_variable_is_reported_not_blanked():
    """A message that goes out reading "Hi {{name}}" is the exact failure the placeholder
    gate exists to stop - and deleting the hole only turns it into "Hi ,"."""
    filled, missing = text.fill("Hi {{name}}, see you {{time}}.", {"name": "Dana"})
    assert missing == ["time"]
    assert "{{time}}" in filled


def test_an_unfilled_playbook_would_be_caught_by_the_placeholder_gate():
    """Belt and braces: even if a playbook were saved with a hole, the same gate that
    guards a freshly written message guards this one."""
    from app.agents.ceo.agent import CeoAgent
    agent = CeoAgent.__new__(CeoAgent)
    filled, _ = text.fill("Hi {{name}}", {})
    assert agent._has_placeholder_data({"body": filled}) is True


def test_variables_are_read_in_the_order_they_appear():
    assert text.extract_variables("{{name}} on {{date}}, cc {{name}}") == ["name", "date"]


# ── Trust attaches to a playbook, never to a category ────────────────────────

def test_automation_is_a_property_of_a_playbook_and_of_nothing_else():
    """The safety argument, as schema: there is nowhere to mark a KIND of email as
    auto-send. Only specific approved wording can carry it."""
    import pathlib
    sql = pathlib.Path("migrations/085_playbooks.sql").read_text(encoding="utf-8")

    def columns_of(table: str) -> str:
        body = sql.split(f"create table if not exists {table}")[1]
        return body.split(");")[0]

    assert "auto_send" in columns_of("playbooks")
    assert "auto_send" not in columns_of("approved_sends")


def test_alex_may_never_grant_automation_to_himself():
    desc = _tool("save_playbook")["description"]
    assert "ONLY if they explicitly said" in desc
    assert "never yours to assume" in desc


def test_alex_may_not_save_a_playbook_on_his_own_initiative():
    desc = _tool("save_playbook")["description"]
    assert "never on your own initiative" in desc


def test_using_a_playbook_demands_real_values():
    desc = _tool("use_playbook")["description"]
    assert "never a guess, never a placeholder" in desc
    assert "ask for that one thing" in desc


# ── What Alex is told about them ─────────────────────────────────────────────

def _prompt(**over):
    args = dict(company={"name": "OurCo"}, connected_integrations=[], departments=[])
    args.update(over)
    return build_system_prompt(**args)


def test_playbooks_are_in_the_snapshot_with_their_variables():
    p = _prompt(playbooks=[
        {"name": "Meeting confirmation", "variables": ["name", "time"], "auto_send": False},
    ])
    assert "APPROVED PLAYBOOKS (1)" in p
    assert "Meeting confirmation" in p
    assert "needs name, time" in p


def test_an_auto_sending_playbook_is_flagged_as_having_no_second_look():
    p = _prompt(playbooks=[
        {"name": "Meeting confirmation", "variables": [], "auto_send": True},
    ])
    assert "SENDS AUTOMATICALLY" in p
    assert "there is no second look" in p


def test_no_playbooks_means_no_block():
    """An empty section is prompt weight on every turn for nothing."""
    assert "APPROVED PLAYBOOKS" not in _prompt()
    assert "APPROVED PLAYBOOKS" not in _prompt(playbooks=[])


# ── The offer is earned, and only ever offered ───────────────────────────────

class _Sends:
    def __init__(self, rows):
        self.rows = rows
        self.recorded = []

    def recent(self, *a, **kw):
        return self.rows

    def record(self, company_id, **kw):
        self.recorded.append(kw)
        return {"id": "s1"}


class _Books:
    def __init__(self):
        self.used = []

    def mark_used(self, pid):
        self.used.append(pid)


def _service(monkeypatch, past_skeletons):
    from app.services.workflow.playbook_service import PlaybookService
    svc = PlaybookService.__new__(PlaybookService)
    svc._sends = _Sends([{"skeleton": s} for s in past_skeletons])
    svc._playbooks = _Books()
    return svc


def test_one_approval_is_not_a_habit(monkeypatch):
    svc = _service(monkeypatch, [])
    out = svc.record_approval("c1", provider="gmail", action_name="gmail-send-email",
                              props={"body": CONFIRM_A})
    assert out["suggest"] is False


def test_the_offer_arrives_once_the_same_wording_has_really_been_approved(monkeypatch):
    prior = [text.skeleton(CONFIRM_A), text.skeleton(CONFIRM_B), text.skeleton(CONFIRM_A)]
    svc = _service(monkeypatch, prior)
    out = svc.record_approval("c1", provider="gmail", action_name="gmail-send-email",
                              props={"body": CONFIRM_A})
    assert out["suggest"] is True
    assert out["times"] >= 3


def test_unrelated_approvals_do_not_add_up(monkeypatch):
    """Three approvals of three different emails is not three approvals of one."""
    svc = _service(monkeypatch, [text.skeleton(CANCEL)] * 5)
    out = svc.record_approval("c1", provider="gmail", action_name="gmail-send-email",
                              props={"body": CONFIRM_A})
    assert out["suggest"] is False


def test_a_playbooks_own_use_is_not_evidence_for_automating_it(monkeypatch):
    """Otherwise it counts its own successes and offers to automate something the founder
    is perfectly happy to confirm each time."""
    svc = _service(monkeypatch, [text.skeleton(CONFIRM_A)] * 9)
    out = svc.record_approval("c1", provider="gmail", action_name="gmail-send-email",
                              props={"body": CONFIRM_A}, playbook_id="pb1")
    assert out["suggest"] is False
    assert svc._playbooks.used == ["pb1"]


def test_recording_happens_only_on_a_successful_send():
    """Counting an attempt that failed would treat a message nobody received as approval
    of it."""
    import inspect
    from app.api.v1 import chat_controller
    src = inspect.getsource(chat_controller.execute_action)
    assert 'if result.get("success"):' in src


# ── An automatic send must actually send ─────────────────────────────────────

def test_a_pre_approved_action_is_sent_not_just_labelled(monkeypatch):
    """The first version of this emitted a "tool_action_auto" action and stopped. Nothing
    on the backend executed it and the chat UI had never heard of it, so "Allow" decided
    correctly and then sent nothing - exactly the half-wired setting it was meant to fix."""
    from app.agents.ceo.agent import CeoAgent
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "c1"
    sent = {}

    def fake_send(provider, action_name, props, *, account_ref=None):
        sent.update({"provider": provider, "action": action_name, "props": props,
                     "account_ref": account_ref})
        return {"success": True, "link": "https://mail/x"}

    monkeypatch.setattr(agent, "_send_now", fake_send)
    result, action = agent._auto_send_result(
        "gmail", "gmail-send-email", "Send email",
        {"to": "d@x.com", "body": "Hi"}, why="set to Allow")

    assert sent["action"] == "gmail-send-email"          # it really went
    assert result["sent"] is True
    assert action["type"] == "tool_action_sent"


def test_a_failed_automatic_send_is_said_out_loud(monkeypatch):
    """The worst outcome here: they were never asked, so they have no reason to check."""
    from app.agents.ceo.agent import CeoAgent
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "c1"
    monkeypatch.setattr(agent, "_send_now",
                        lambda *a, **k: {"success": False, "error": "mailbox full"})

    result, action = agent._auto_send_result(
        "gmail", "gmail-send-email", "Send email", {"to": "d@x.com"}, why="Allow")

    assert result["sent"] is False
    assert action["type"] == "error"
    assert "no reason to suspect" in result["instruction"]


def test_an_automatic_send_says_why_it_needed_no_confirmation(monkeypatch):
    """Otherwise it reads as something happening behind their back."""
    from app.agents.ceo.agent import CeoAgent
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "c1"
    monkeypatch.setattr(agent, "_send_now", lambda *a, **k: {"success": True})

    result, action = agent._auto_send_result(
        "gmail", "gmail-send-email", "x", {}, why="the “Meeting confirmation” playbook")

    assert "playbook" in action["why"]
    assert "WHY it went without asking" in result["instruction"]


def test_an_automatic_send_is_not_evidence_for_more_automation():
    """It went out under a standing permission, not a fresh human yes. Counting it would
    let automatic sends bootstrap further automatic sends."""
    import inspect
    from app.agents.ceo.agent import CeoAgent
    src = inspect.getsource(CeoAgent._auto_send_result)
    assert "record_approval" not in src
    assert "NOT recorded as evidence" in src


def test_the_offer_is_offered_and_never_applied():
    import inspect
    from app.api.v1 import chat_controller
    src = inspect.getsource(chat_controller.execute_action)
    assert "playbook_offer" in src
    # Nothing in the confirmation path may switch automation on.
    assert "set_auto_send" not in src
