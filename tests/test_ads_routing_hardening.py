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
    monkeypatch.setattr(router, "_route_llm", lambda *a, **k: second)
    out = router._confirm_chat_verdict(
        first, "check this ad copy for Google Ads please",
        [], [], "", has_pending_approval=False, role_homes={},
    )
    assert out.action == "delegate"
    assert out.role == "google_ads_manager"
    assert "overturned" in (out.reason or "")


def test_confirm_agreed_chat_keeps_tool_loop_on(monkeypatch):
    router = IntentRouter()
    first = RouteDecision(action="chat", source="llm", needs_tools=False)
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
