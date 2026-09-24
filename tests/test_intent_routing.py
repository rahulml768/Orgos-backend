"""Routing must follow intent and the live roster, not a tool's name or a guessed team.

Both halves come from one request - "Create a competitor dossier on Ahrefs":

1. It was answered with "which date range?" because "ahrefs" sat in a vendor regex meaning
   "periodic report". The window nudge forbids every tool, so the research never ran.
   Classification now belongs to the router LLM (ask_report_window).
2. It was then handed to an "HR & People research analyst" that does not exist, because the
   LLM picks role and department independently and nothing checked they belong together.
"""

import app.agents.intent_router as ir
from app.agents.intent_router import IntentRouter, RouteDecision


def test_founders_diary_is_not_a_social_media_calendar():
    router = IntentRouter()
    assert router._is_quinn_ops(
        "Check my calendar connection and tell me what's on my calendar today"
    ) is False
    assert router._is_quinn_ops("Build next week's social media posting calendar") is True


def test_a_wrong_specialist_route_cannot_steal_the_founders_diary(monkeypatch):
    wrong = RouteDecision(action="delegate", department="Marketing",
                          role="social_media_manager", source="llm")
    out = _route(monkeypatch, "Check what is on my calendar today", wrong)
    assert out.action == "chat" and out.needs_tools is True


def test_founder_day_and_focus_plans_stay_with_alex(monkeypatch):
    stolen = RouteDecision(action="delegate", department="Marketing",
                           role="campaign_manager", source="llm")
    for msg in (
        "mere liye 90 days focus plan bna de",
        "make a 90 day focus plan for me",
        "kal ka plan",
        "tomorrow's plan",
        "kal shaam 5 baje remind kar dena standup ke liye",
        "kal 2 ghante focus time reserve kar do writing ke liye",
        "12 ghante ka focus block reserve karo",
        "python.org pe Python 3.14 release announce ho jaye to mujhe bata dena. 30 din tak watch rakho.",
        "example.com pe homepage exist karta hai — ye condition watch karo 30 din tak.",
        "meri saved watches dikhao",
        "tell me when python.org announces 3.14",
        "US Eastern timezone mein kal 1 hour ka free window kab hai?",
        "kal subah se next 2 hours mein free slots dikhao",
        "is Sunday ko 2 ghante ka free slot dhundo",
        "kya 1 September 2026 ko 10:00 se 11:00 IST free tha?",
        "kal 3pm se 2pm free hai kya?",
        "parso ka plan",
    ):
        out = _route(monkeypatch, msg, stolen)
        assert out.action == "chat" and out.needs_tools is True, msg


def test_a_90_day_ads_campaign_plan_still_goes_to_marketing(monkeypatch):
    stolen = RouteDecision(action="delegate", department="Marketing",
                           role="campaign_manager", source="llm")
    out = _route(monkeypatch, "make a 90 day Meta ads campaign plan", stolen)
    assert out.action == "delegate" and out.role == "campaign_manager"


def test_implied_need_cannot_steal_a_founder_focus_plan():
    router = IntentRouter()
    original = RouteDecision(action="delegate", department="Marketing", source="llm")
    router._read_implied_need = lambda msg: "campaign_plan"
    out = router._settle_implied_need(
        "mere liye 90 days focus plan bna de", original, ["Marketing"])
    assert out.action == "chat" and out.needs_tools is True


def test_a_wrong_team_route_cannot_steal_the_unanswered_queue(monkeypatch):
    wrong = RouteDecision(action="delegate", department="Marketing", source="llm")
    out = _route(
        monkeypatch,
        "Who is waiting on a reply from us? Check the real inbox and do not send anything.",
        wrong,
    )
    assert out.action == "chat" and out.needs_tools is True


def test_drafting_for_the_unanswered_queue_remains_delegable(monkeypatch):
    wrong = RouteDecision(action="delegate", department="Marketing", source="llm")
    out = _route(monkeypatch, "Draft replies for everyone waiting on a response", wrong)
    assert out.action == "delegate"


def test_one_recipient_meeting_email_stays_with_alex(monkeypatch):
    wrong = RouteDecision(
        action="delegate", department="Marketing", role="social_media_manager",
        source="llm",
    )
    out = _route(
        monkeypatch,
        "Send the coffee meeting options to rahul.mittal@nucleoanalytics.com now",
        wrong,
    )
    assert out.action == "chat" and out.needs_tools is True


def test_an_email_campaign_still_belongs_to_a_specialist(monkeypatch):
    delegated = RouteDecision(
        action="delegate", department="Marketing", role="email_ops", source="llm",
    )
    out = _route(
        monkeypatch,
        "Send the newsletter campaign to subscribers from team@nucleoanalytics.com",
        delegated,
    )
    assert out.action == "delegate" and out.role == "email_ops"

DEPTS = [{"name": "Marketing"}]


def _route(monkeypatch, message, llm_decision):
    """Route `message` with the router LLM stubbed to return `llm_decision`."""
    router = IntentRouter()
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: llm_decision)
    monkeypatch.setattr(router, "_read_implied_need", lambda *a, **k: "leave")
    # The cross-request cache is module-level and would leak decisions between tests.
    monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)
    return router.route(message, [], departments=DEPTS)


def test_competitor_research_on_a_tool_vendor_is_not_a_windowed_report(monkeypatch):
    """The reported bug: naming Ahrefs must not hijack the turn into a date-range question."""
    delegated = RouteDecision(action="delegate", department="Marketing",
                              role="research_analyst", task="competitor dossier on Ahrefs",
                              source="llm", reason="research")
    decision = _route(monkeypatch, "Create a competitor dossier on Ahrefs.", delegated)

    assert decision.ask_report_window is False
    assert decision.action == "delegate"
    assert decision.nudge() is None or "window" not in decision.nudge().lower()


def test_windowless_report_flips_the_turn_to_a_single_question(monkeypatch):
    """When the LLM says a window is missing, work must not start in the same turn."""
    delegated = RouteDecision(action="delegate", department="Marketing",
                              role="marketing_analyst", task="analytics report",
                              source="llm", reason="analytics",
                              ask_report_window=True)
    decision = _route(monkeypatch, "Send me the analytics report.", delegated)

    assert decision.ask_report_window is True
    # Flipped to chat so the nudge can ask, rather than delegating the report immediately.
    assert decision.action == "chat"
    assert "window" in decision.nudge().lower()


def test_window_flag_leaves_an_already_chat_turn_alone(monkeypatch):
    chat = RouteDecision(action="chat", source="llm", reason="analytics",
                         ask_report_window=True)
    decision = _route(monkeypatch, "How's our traffic doing?", chat)

    assert decision.action == "chat"
    assert decision.ask_report_window is True


def test_router_no_longer_classifies_the_window_by_vendor_name():
    """Guard against a vendor/keyword list creeping back in as the trigger."""
    assert not hasattr(ir, "_report_needs_window")
    assert not hasattr(ir, "_REPORT_NEEDS_WINDOW")


# ── role ↔ department consistency ───────────────────────────────────────────────
# The LLM picks a role and a department independently. "Create a competitor dossier on
# Ahrefs" was routed to an "HR & People research analyst" that does not exist, so the
# delegation failed and the founder was asked to create the agent instead.

ROSTER = [
    {"role": "research_analyst", "name": "Morgan", "departments": {"name": "Marketing"}},
    {"role": "content_writer", "name": "Blake", "departments": {"name": "Marketing"}},
    {"role": "recruiter", "name": "Robin", "departments": {"name": "HR & People"}},
]
TWO_DEPTS = [{"name": "Marketing"}, {"name": "HR & People"}]


def _route_with_roster(monkeypatch, message, llm_decision, roster=ROSTER):
    router = IntentRouter()
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: llm_decision)
    monkeypatch.setattr(router, "_read_implied_need", lambda *a, **k: "leave")
    monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)
    return router.route(message, [], departments=TWO_DEPTS, agents=roster)


def test_role_is_rerouted_to_the_department_that_actually_staffs_it(monkeypatch):
    misrouted = RouteDecision(action="delegate", department="HR & People",
                              role="research_analyst", task="competitor dossier on Ahrefs",
                              source="llm", reason="research")
    decision = _route_with_roster(monkeypatch, "Create a competitor dossier on Ahrefs.", misrouted)

    assert decision.department == "Marketing"
    assert decision.role == "research_analyst"
    assert decision.action == "delegate"


def test_correct_department_is_left_alone(monkeypatch):
    ok = RouteDecision(action="delegate", department="Marketing", role="research_analyst",
                       task="dossier", source="llm", reason="research")
    assert _route_with_roster(monkeypatch, "Dossier on Ahrefs.", ok).department == "Marketing"


def test_role_staffed_by_two_teams_keeps_the_llm_choice(monkeypatch):
    """With a real choice available, the LLM's pick stands - we only fix impossible ones."""
    roster = ROSTER + [
        {"role": "research_analyst", "name": "Noa", "departments": {"name": "HR & People"}},
    ]
    picked = RouteDecision(action="delegate", department="HR & People",
                           role="research_analyst", task="dossier", source="llm",
                           reason="research")
    decision = _route_with_roster(monkeypatch, "Dossier on someone.", picked, roster=roster)
    assert decision.department == "HR & People"


def test_unknown_role_is_not_rerouted(monkeypatch):
    """A role the roster has never heard of gives us nothing to correct towards."""
    unknown = RouteDecision(action="delegate", department="HR & People",
                            role="mystery_specialist", task="something", source="llm",
                            reason="x")
    assert _route_with_roster(monkeypatch, "Do something.", unknown).department == "HR & People"


def test_every_agent_role_has_a_catalog_entry():
    """A role missing from ROLE_CATALOG routes on its DB intro line alone, which says
    nothing about what it owns - that gap is what sent a competitor dossier to HR."""
    import pathlib
    import re

    roles = set()
    for path in pathlib.Path("app/agents").rglob("*.py"):
        for m in re.finditer(r'^\s*ROLE = "(\w+)"', path.read_text(encoding="utf-8"), re.M):
            roles.add(m.group(1))
    # Directors coordinate rather than receive work; the external adapter is not a craft.
    routable = {r for r in roles if "director" not in r and r != "external_agent"}

    missing = sorted(routable - set(ir.ROLE_CATALOG))
    assert not missing, f"ROLE_CATALOG is missing an ownership line for: {missing}"


def test_roles_table_describes_what_a_role_owns():
    """The live roster must pick up the catalog's craft description, not the intro line."""
    table = ir._roles_from_agents([
        {"role": "research_analyst", "name": "Morgan",
         "system_prompt": "You are Morgan, the Research Analyst."},
    ])
    assert "Morgan" in table["research_analyst"]
    assert "competitor dossier" in table["research_analyst"].lower()


# ── the ask-first gate must not re-ask for a window the router ruled out ────────
# "Create a competitor dossier on Ahrefs" was answered with a date-range picker three
# separate times, from three differently-worded questions. Prompt guidance did not hold, so
# the invariant is enforced instead: two gates cannot disagree about whether a period applies.

import pytest


@pytest.mark.parametrize("question,options,expected", [
    # Real questions this gate produced, each worded differently by the model.
    ("Which time window should the Ahrefs competitor dossier cover?",
     ["Last 30 days", "Last quarter", "Last year", "Custom range"], True),
    ("Which window would you like for the report - last 30 days, 90 days, "
     "12 months, or a custom date range?", [], True),
    ("What period should the analytics report cover?",
     ["Last 7 days", "Last month", "Year to date"], True),
    ("Pick a range", ["Jan-Mar 2026", "Apr-Jun 2026"], True),
    # Must NOT fire: a bare number is not a date. A budget picker was swallowed as one
    # while the detector reused the deliberately-loose reply parser.
    ("What is your monthly ad budget?", ["$1-5k", "$5-20k", "$20k+"], False),
    ("How many leads do you want?", ["10", "25", "50"], False),
    ("What should the image show, and where will you use it?",
     ["LinkedIn post", "Blog header", "Ad creative"], False),
    ("Which competitors should we compare against?", ["Semrush", "Moz"], False),
    ("Anything else?", [], False),
])
def test_time_window_question_is_detected_from_its_options(question, options, expected):
    assert ir.asks_for_a_time_window(question, options) is expected


def test_detection_does_not_depend_on_the_wording():
    """The phrasing varies with whichever model wrote it; the options do not."""
    period_options = ["Last 30 days", "Last quarter", "Last year"]
    assert ir.asks_for_a_time_window("Some wording nobody predicted", period_options)


def test_implied_need_sends_outbound_this_week_to_quinn(monkeypatch):
    """Live miss: director opened a paid campaign and asked for a landing URL."""
    router = IntentRouter()
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: RouteDecision(
        action="delegate", department="Marketing", role=None, source="llm"))
    monkeypatch.setattr(router, "_read_implied_need", lambda *a, **k: "outbound_now")
    monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)
    out = router.route(
        "we should have something going out this week, you decide what",
        [], departments=DEPTS,
    )
    assert out.action == "delegate"
    assert out.role == "social_media_manager"


def test_implied_need_sends_invisible_company_to_quinn(monkeypatch):
    router = IntentRouter()
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: RouteDecision(
        action="delegate", department="Marketing", role=None, source="llm"))
    monkeypatch.setattr(router, "_read_implied_need", lambda *a, **k: "outbound_now")
    monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)
    out = router.route(
        "our competitors are everywhere and we're nowhere",
        [], departments=DEPTS,
    )
    assert out.role == "social_media_manager"


def test_implied_need_does_not_steal_a_named_plan(monkeypatch):
    """A marketing plan is Parker's job; the outbound settle must not grab it."""
    router = IntentRouter()
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: RouteDecision(
        action="delegate", department="Marketing", role="campaign_manager",
        source="llm"))
    monkeypatch.setattr(router, "_read_implied_need", lambda *a, **k: "outbound_now")
    monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)
    out = router.route(
        "we're launching next month, I need a marketing plan for it",
        [], departments=DEPTS,
    )
    assert out.role == "campaign_manager"


def test_protect_focus_is_not_a_slot_lookup():
    from app.agents.intent_router import is_protect_focus
    assert is_protect_focus("12 ghante ka focus block reserve karo") is True
    assert is_protect_focus("kal subah se next 2 hours mein free slots dikhao") is False
    assert is_protect_focus("kal 2 ghante focus time reserve kar do") is True
def test_blog_brief_is_not_stolen_by_existing_copy_guard():
    from app.agents.intent_router import IntentRouter
    from app.agents.brief_checks import refers_to_existing_copy

    router = object.__new__(IntentRouter)
    assert not refers_to_existing_copy("Ask the content writer to write an introduction.")
    assert not router._is_quinn_ops(
        "Ask the content writer to draft a blog introduction. This is a fictional draft only.")
    assert not router._is_quinn_ops("Shorten that same introduction to one paragraph.")
    assert router._is_quinn_ops("Adapt this blog draft for LinkedIn.")
