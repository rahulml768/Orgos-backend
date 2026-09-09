"""Hardening around Ads/routing failures - measured bugs, regression-locked.

Covers the chain that turned "check Google Ads / why conversions zero" into
memory answers, wrong specialists, invented policy rulings, and stall windows.
No live LLM / Ads API - every path is mocked.
"""

from __future__ import annotations

from types import SimpleNamespace

import app.agents.intent_router as ir
from app.agents.base import EmployeeAgent
from app.agents.ceo.turn_steering import correct_tool_call
from app.agents.intent_router import (
    IntentRouter, RouteDecision, _is_point_in_time_diagnosis,
)
from app.agents.language_pref import deliverable_language_block


# ── language preamble vs planner truncation ───────────────────────────────────

def test_job_text_sees_past_the_language_preamble():
    block = deliverable_language_block("instagram post banao", "x")
    assert len(block) > 200
    wrapped = block + "audit google ads account and conversion tracking health"
    job = EmployeeAgent._job_text(wrapped)
    assert job.startswith("audit google ads")
    assert "LANGUAGE" not in job
    # Truncation the planner uses still keeps the real work.
    assert "conversion tracking" in job[:600]


# ── diagnosis ≠ report window ─────────────────────────────────────────────────

def test_point_in_time_diagnosis_helper():
    assert _is_point_in_time_diagnosis("why are our conversions zero")
    assert _is_point_in_time_diagnosis("is conversion tracking set up right")
    assert _is_point_in_time_diagnosis("check this ad copy for Google Ads")
    assert not _is_point_in_time_diagnosis(
        "how did we do last month on Google Ads")
    assert not _is_point_in_time_diagnosis(
        "Google Ads performance report for the last 30 days")


def test_router_drops_window_on_ads_diagnosis(monkeypatch):
    """google_ads_manager is WINDOWED_ROLES - prompt alone still asked 30/90/12."""
    router = IntentRouter()
    stalled = RouteDecision(
        action="delegate", department="Marketing", role="google_ads_manager",
        source="llm", ask_report_window=True, reason="ads diagnosis",
    )
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: stalled)
    monkeypatch.setattr(router, "_confirm_chat_verdict", lambda d, *a, **k: d)
    monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)

    d = router.route(
        "why are our conversions zero",
        [],
        departments=[{"name": "Marketing"}],
        agents=[{
            "role": "google_ads_manager", "name": "Avery",
            "departments": {"name": "Marketing"},
        }],
    )
    assert d.ask_report_window is False
    assert d.action == "delegate"
    assert d.role == "google_ads_manager"


def test_router_still_asks_window_for_ads_performance_report(monkeypatch):
    router = IntentRouter()
    needs = RouteDecision(
        action="delegate", department="Marketing", role="google_ads_manager",
        source="llm", ask_report_window=True, reason="period report",
    )
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: needs)
    monkeypatch.setattr(router, "_confirm_chat_verdict", lambda d, *a, **k: d)
    monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)

    d = router.route(
        "how did we do on Google Ads last month",
        [],
        departments=[{"name": "Marketing"}],
        agents=[{
            "role": "google_ads_manager", "name": "Avery",
            "departments": {"name": "Marketing"},
        }],
    )
    # Period report → window ask flips the turn to chat (existing gate).
    assert d.ask_report_window is True
    assert d.action == "chat"


# ── chat verdict confirmation (option 2) ──────────────────────────────────────

def test_confirm_overturns_chat_when_second_pass_sees_work(monkeypatch):
    router = IntentRouter()
    first = RouteDecision(action="chat", source="llm", reason="thought it was chat")
    second = RouteDecision(
        action="delegate", department="Marketing", role="google_ads_manager",
        source="llm", reason="ads copy check",
    )
    calls = []

    def reconsider(*args, **kwargs):
        calls.append(kwargs)
        return second

    monkeypatch.setattr(router, "_route_llm", reconsider)
    out = router._confirm_chat_verdict(
        first, "check this ad copy for Google Ads please",
        [], [], "", has_pending_approval=False, role_homes={},
    )
    assert out.action == "delegate"
    assert out.role == "google_ads_manager"
    assert "overturned" in (out.reason or "")
    assert calls == [{"has_pending_approval": False, "role_homes": {},
                      "chat_challenge": True}]


def test_confirm_agreed_chat_keeps_tool_loop_on(monkeypatch):
    router = IntentRouter()
    first = RouteDecision(action="chat", source="llm", needs_tools=False)
    monkeypatch.setattr(
        "app.agents.ceo.turn_steering.needs_a_lookup", lambda message: True,
    )
    monkeypatch.setattr(
        router, "_route_llm",
        lambda *a, **k: RouteDecision(action="chat", source="llm"),
    )
    out = router._confirm_chat_verdict(
        first, "check this ad copy for Google Ads please",
        [], [], "", has_pending_approval=False, role_homes={},
    )
    assert out.action == "chat"
    assert out.needs_tools is True


def test_confirm_skips_extra_call_on_greetings(monkeypatch):
    router = IntentRouter()
    calls = []

    def boom(*a, **k):
        calls.append(1)
        return None

    monkeypatch.setattr(router, "_route_llm", boom)
    out = router._confirm_chat_verdict(
        RouteDecision(action="chat", source="llm"),
        "hi", [], [], "", has_pending_approval=False, role_homes={},
    )
    assert out.action == "chat"
    assert calls == []


# ── role binding ──────────────────────────────────────────────────────────────

def test_router_role_overwrites_alex_wrong_specialist(monkeypatch):
    monkeypatch.setattr(
        "app.agents.ceo.turn_steering._role_exists", lambda *a, **k: True)
    route = RouteDecision(
        action="delegate", department="Marketing", role="google_ads_manager")
    name, args = correct_tool_call(
        "delegate_to_specialist",
        {"role": "demand_gen_specialist", "department": "Marketing",
         "task": "google ads health check"},
        route=route, user_message="google ads account ka health check karo",
        iteration=0, force_first_tool=False, routed_tool=None, company_id="c1",
    )
    assert name == "delegate_to_specialist"
    assert args["role"] == "google_ads_manager"


def test_role_overwrite_skipped_when_routed_role_not_hired(monkeypatch):
    monkeypatch.setattr(
        "app.agents.ceo.turn_steering._role_exists", lambda *a, **k: False)
    route = RouteDecision(
        action="delegate", department="Marketing", role="google_ads_manager")
    _, args = correct_tool_call(
        "delegate_to_specialist",
        {"role": "demand_gen_specialist", "department": "Marketing", "task": "x"},
        route=route, user_message="x", iteration=0, force_first_tool=False,
        routed_tool=None, company_id="c1",
    )
    assert args["role"] == "demand_gen_specialist"


# ── unchecked platform claim ──────────────────────────────────────────────────

def _long_reply(extra: str = "") -> str:
    return (" ".join(["word"] * 28) + " " + extra).strip()


def test_unchecked_claim_skips_when_work_was_delegated(monkeypatch):
    from app.agents.ceo.agent import CeoAgent

    agent = CeoAgent.__new__(CeoAgent)
    called = []
    monkeypatch.setattr(
        "app.agents.ceo.agent._llm_call",
        lambda *a, **k: called.append(1) or SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))]),
    )
    out = agent._unchecked_platform_claim(
        _long_reply("your budget is forty dollars a day."),
        [{"type": "department_delegated"}],
    )
    assert out == ""
    assert called == []


def test_goal_measured_alone_does_not_count_as_grounding(monkeypatch):
    """Bookkeeping must not short-circuit the check - that was the measured hole."""
    from app.agents.ceo.agent import CeoAgent

    agent = CeoAgent.__new__(CeoAgent)
    called = []

    def fake_llm(*a, **k):
        called.append(1)
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(
                content='{"claims": false, "quote": ""}'))])

    monkeypatch.setattr("app.agents.ceo.agent._llm_call", fake_llm)
    out = agent._unchecked_platform_claim(
        _long_reply("this ad would be disapproved under unfair claims."),
        [{"type": "goal_measured"}],
    )
    assert called == [1]
    assert out == ""


# ── Ads policy check refusal ──────────────────────────────────────────────────

def test_check_ad_copy_refuses_cleanly_without_search_campaign(monkeypatch):
    import asyncio
    from app.services.analytics.google_ads_api_service import GoogleAdsApiService

    svc = GoogleAdsApiService()

    async def fake_cid(*a, **k):
        return "1234567890"

    async def fake_rows(*a, **k):
        return []

    monkeypatch.setattr(svc, "customer_id", fake_cid)
    monkeypatch.setattr(svc, "_rows", fake_rows)
    monkeypatch.setattr(svc, "_copy_problems", lambda *a, **k: [])

    out = asyncio.run(svc.check_ad_copy(
        "co", "", ["Headline one", "Headline two", "Headline three"],
        ["Description one here", "Description two here"],
    ))
    assert out.get("policy_check_unavailable") is True
    assert out.get("success") is False
    instr = out.get("instruction") or ""
    assert "DO NOT" in instr
    assert "opinion" in instr.lower() or "policy" in instr.lower()


# ── ask-tools deferral ────────────────────────────────────────────────────────

def test_ask_tool_deferred_while_plan_unrun(monkeypatch):
    class _Stub(EmployeeAgent):
        ROLE = "google_ads_manager"

        def __init__(self):
            self.node = {"role": self.ROLE, "name": "Avery"}
            self._plan = ["check_ad_copy", "audit_google_account"]
            self._asked_before_acting = False
            self._call_cache = {}
            self.company_id = "c1"

        def _plan_shortfall(self):
            return ["check_ad_copy"]

        def _dispatch_call(self, name, args, delegations):
            raise AssertionError(f"{name} should have been deferred")

    agent = _Stub()
    result, action = agent._execute("clarify", {"question": "send CSV?"}, [])
    assert result.get("not_yet") is True
    assert "check_ad_copy" in result.get("unrun_plan", [])
    assert action.get("deferred") is True
    # Second ask is allowed (founder should hear a real question after looking).
    agent._plan = []
    agent._dispatch_call = lambda *a, **k: ({"ok": True}, {"type": "clarified"})
    result2, _ = agent._execute("clarify", {"question": "still stuck?"}, [])
    assert result2.get("ok") is True


# ── wrong specialist (not wrong tool) ─────────────────────────────────────────

def test_paid_google_ads_ask_helper():
    from app.agents.intent_router import _is_our_paid_google_ads_ask

    assert _is_our_paid_google_ads_ask("hamare ads approve hue hain ya disapproved")
    assert _is_our_paid_google_ads_ask("pichhle 30 din me ads par kitna kharch hua")
    assert _is_our_paid_google_ads_ask("kuch aisa hai jo paisa barbaad kar raha ho abhi")
    assert _is_our_paid_google_ads_ask("konse keywords paisa barbaad kar rahe hain")
    assert _is_our_paid_google_ads_ask("google ads account ka health check karo")
    # Measured 7/8 miss: Hinglish conversion-zero has no "ads" word.
    assert _is_our_paid_google_ads_ask("hamare conversions zero kyun dikha rahe hain?")
    assert _is_our_paid_google_ads_ask("why are our conversions zero")
    assert _is_our_paid_google_ads_ask("ads se kitna revenue aaya last 30 days")
    assert _is_our_paid_google_ads_ask("Google Ads ka CPL aur cost per meeting batao")
    # Meta named → not Google
    assert not _is_our_paid_google_ads_ask("meta ads par kitna kharch hua")
    assert not _is_our_paid_google_ads_ask("facebook ads approve hue kya")
    # Advice / GA4-only
    assert not _is_our_paid_google_ads_ask("hamara ads budget kya hona chahiye")
    assert not _is_our_paid_google_ads_ask("ga4 channel report for last 30 days")


def test_point_in_time_covers_hinglish_conversions_zero():
    assert _is_point_in_time_diagnosis("hamare conversions zero kyun dikha rahe hain?")
    assert _is_point_in_time_diagnosis("why are our conversions zero")


def test_router_forces_logan_not_meta_or_analyst(monkeypatch):
    """Measured: approve→Meta, spend→GA4 analyst, waste→scan_opportunities."""
    from app.agents.intent_router import _is_our_paid_google_ads_ask  # noqa: F401

    agents = [{
        "role": "google_ads_manager", "name": "Logan",
        "departments": {"name": "Marketing"},
    }, {
        "role": "meta_ads_manager", "name": "Kai",
        "departments": {"name": "Marketing"},
    }, {
        "role": "marketing_analyst", "name": "Casey",
        "departments": {"name": "Marketing"},
    }]
    wrong_routes = [
        ("hamare ads approve hue hain ya disapproved",
         RouteDecision(action="delegate", department="Marketing",
                       role="meta_ads_manager", source="llm")),
        ("pichhle 30 din me ads par kitna kharch hua",
         RouteDecision(action="delegate", department="Marketing",
                       role="marketing_analyst", source="llm",
                       ask_report_window=False)),
        ("kuch aisa hai jo paisa barbaad kar raha ho abhi",
         RouteDecision(action="chat", source="llm", needs_tools=True,
                       reason="scan opportunities")),
    ]
    for message, wrong in wrong_routes:
        router = IntentRouter()
        monkeypatch.setattr(router, "_route_llm", lambda *a, w=wrong, **k: w)
        monkeypatch.setattr(router, "_confirm_chat_verdict", lambda d, *a, **k: d)
        monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
        monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)
        d = router.route(
            message, [],
            departments=[{"name": "Marketing"}],
            agents=agents,
            connected=["google_ads"],
        )
        assert d.action == "delegate", message
        assert d.role == "google_ads_manager", message


def test_router_leaves_meta_when_meta_named(monkeypatch):
    router = IntentRouter()
    meta = RouteDecision(
        action="delegate", department="Marketing", role="meta_ads_manager",
        source="llm",
    )
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: meta)
    monkeypatch.setattr(router, "_confirm_chat_verdict", lambda d, *a, **k: d)
    monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)
    d = router.route(
        "facebook ads par kitna kharch hua last 30 days",
        [],
        departments=[{"name": "Marketing"}],
        agents=[{
            "role": "meta_ads_manager", "name": "Kai",
            "departments": {"name": "Marketing"},
        }],
        connected=["google_ads"],
    )
    assert d.role == "meta_ads_manager"


def test_router_skips_google_belt_when_ads_not_connected(monkeypatch):
    """Only Meta paid connected + Meta named → leave Meta. GA4-only + ads spend
    still forces Logan (analyst cannot read ad spend)."""
    router = IntentRouter()
    analyst = RouteDecision(
        action="delegate", department="Marketing", role="marketing_analyst",
        source="llm",
    )
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: analyst)
    monkeypatch.setattr(router, "_confirm_chat_verdict", lambda d, *a, **k: d)
    monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)
    d = router.route(
        "pichhle 30 din me ads par kitna kharch hua",
        [],
        departments=[{"name": "Marketing"}],
        agents=[{
            "role": "marketing_analyst", "name": "Casey",
            "departments": {"name": "Marketing"},
        }, {
            "role": "google_ads_manager", "name": "Logan",
            "departments": {"name": "Marketing"},
        }],
        connected=["google_analytics"],  # GA4 only - still Logan for ad spend
    )
    assert d.role == "google_ads_manager"


def test_router_meta_only_generic_ads_left_to_llm(monkeypatch):
    """Meta connected, Google not, Meta not named - do not steal for Logan."""
    router = IntentRouter()
    meta = RouteDecision(
        action="delegate", department="Marketing", role="meta_ads_manager",
        source="llm",
    )
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: meta)
    monkeypatch.setattr(router, "_confirm_chat_verdict", lambda d, *a, **k: d)
    monkeypatch.setattr(ir, "_route_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(ir, "_route_cache_put", lambda *a, **k: None)
    d = router.route(
        "pichhle 30 din me ads par kitna kharch hua",
        [],
        departments=[{"name": "Marketing"}],
        agents=[{
            "role": "meta_ads_manager", "name": "Kai",
            "departments": {"name": "Marketing"},
        }],
        connected=["meta_ads"],
    )
    assert d.role == "meta_ads_manager"