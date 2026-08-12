"""Asking who should own the work only makes sense once somebody could own it.

Measured on a workspace with zero departments installed: four turns in a row of "Marketing
or an SEO specialist?" - including one right after the founder answered "haan kar do", and
one right after they wrote "tum khud karo, kisi team ko mat do". No work was ever started.
The ask_owner directive forbids doing the work, so the loop could not break itself, and
every option it named was a team that did not exist.
"""

from __future__ import annotations

from app.agents.intent_router import IntentRouter

INSTALLED = ["Marketing", "Sales"]


def _decide(data: dict, dept_names: list[str]):
    return IntentRouter()._decision_from(data, dept_names)


# ── nothing installed: never ask, always act ──────────────────────────────────

def test_ask_owner_with_no_teams_becomes_work_on_the_proposed_team():
    d = _decide({"action": "ask_owner", "options": ["Marketing", "SEO specialist"],
                 "task": "write the memo"}, [])
    assert d.action == "delegate"
    assert d.department == "Marketing"


def test_ask_owner_with_no_teams_and_no_candidates_falls_to_chat():
    """Alex's own instructions then apply - act, and delegate if a specialist is needed."""
    d = _decide({"action": "ask_owner", "options": [], "task": "research it"}, [])
    assert d.action == "chat"


def test_unowned_work_with_no_teams_installed_does_not_bounce_to_ask_owner():
    """The second route into the same question: work to do, no team resolved, none named."""
    d = _decide({"action": "delegate", "department": "Legal", "task": "review the ToS",
                 "user_named_team": False, "options": ["Legal", "Compliance"]}, [])
    assert d.action != "ask_owner"


# ── teams installed: the question is still worth asking ───────────────────────

def test_ask_owner_survives_when_there_are_teams_to_choose_between():
    d = _decide({"action": "ask_owner", "options": ["Marketing", "Sales"],
                 "task": "build an ICP"}, INSTALLED)
    assert d.action == "ask_owner"
    assert d.options == ["Marketing", "Sales"]


def test_unowned_work_still_asks_when_teams_exist():
    d = _decide({"action": "delegate", "department": "Ops", "task": "sort this out",
                 "user_named_team": False, "options": ["Marketing", "Sales"]}, INSTALLED)
    assert d.action == "ask_owner"


def test_a_catalog_team_is_still_offered_for_install_rather_than_asked_about():
    """Marketing is a real template - the answer is an Install & run card, not a question."""
    d = _decide({"action": "ask_owner", "options": ["Marketing"],
                 "task": "write a blog post"}, [])
    assert d.action == "delegate"
    assert d.department == "Marketing"
