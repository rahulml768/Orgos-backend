"""Offline checks for actual execution, delivery retries and unattended boundaries."""

import asyncio
from datetime import datetime, timezone
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import main
from app.agents.base import EmployeeAgent
from app.agents.ceo.agent import CeoAgent
from app.agents.marketing.google_ads_manager import GoogleAdsManager
from app.services.company.proactive_service import ProactiveService


def test_timeout_does_not_start_a_second_copy_and_completion_releases_the_job():
    release, finished = Event(), Event()
    calls = []

    def run():
        calls.append(True)
        try:
            assert release.wait(2)
            return "done"
        finally:
            finished.set()

    service = SimpleNamespace(run=run, other=lambda: "independent")

    async def scenario():
        try:
            assert await main._step("original", service, "run", timeout=.02) is None
            assert await main._step("renamed", service, "run", timeout=.2) is None
            assert calls == [True]
            assert await main._step("other", service, "other") == "independent"
        finally:
            release.set()
        assert await asyncio.to_thread(finished.wait, 1)
        assert await main._step("retry", service, "run") == "done"

    asyncio.run(scenario())
    assert len(calls) == 2


def specialist(cls=EmployeeAgent, restricted=False):
    agent = cls.__new__(cls)
    agent.node = {"name": "Test", "role": "test"}
    agent._restricted = restricted
    agent._plan = None
    agent._dispatch_call = Mock(return_value=({"ok": True}, {"type": "read"}))
    return agent


@pytest.mark.parametrize("name", ["manage_keywords", "manage_ad", "experiment",
                                  "run_ppc_automation", "create_conversion_action",
                                  "request_approval", "run_command"])
def test_unattended_ads_cannot_execute_tools_outside_its_declared_reads(name):
    agent = specialist(GoogleAdsManager, restricted=True)
    result, action = agent._execute(name, {}, [])
    assert "error" in result and action["type"] == "error"
    agent._dispatch_call.assert_not_called()


@pytest.mark.parametrize("name", GoogleAdsManager._READ_ONLY_TOOLS)
def test_declared_ads_reads_are_both_offered_and_executable(name):
    agent = specialist(GoogleAdsManager, restricted=True)
    offered = [{"function": {"name": name}}, {"function": {"name": "request_approval"}}]
    assert agent._apply_restriction(offered) == offered[:1]
    assert agent._execute(name, {}, [])[0]["ok"]
    agent._dispatch_call.assert_called_once()


def test_long_tool_arguments_do_not_share_a_cached_result():
    agent = specialist()
    first = {"body": "shared " * 100, "recipient": "one@example.com"}
    second = {**first, "recipient": "two@example.com"}
    agent._execute("send_email", first, [])
    agent._execute("send_email", second, [])
    agent._execute("send_email", dict(reversed(list(first.items()))), [])
    assert agent._dispatch_call.call_count == 2


@pytest.mark.parametrize("args", [[], "text", 3])
def test_specialist_rejects_non_object_arguments_without_dispatch(args):
    agent = specialist()
    assert agent._execute("send_email", args, [])[1]["type"] == "error"
    agent._dispatch_call.assert_not_called()


@pytest.mark.parametrize("restricted", [True, False])
@pytest.mark.parametrize("cross_department", [True, False])
def test_consulted_agents_inherit_the_callers_execution_restrictions(monkeypatch, restricted, cross_department):
    from app.agents import registry
    from app.repositories.department_repository import DepartmentRepository

    caller = specialist(restricted=restricted)
    caller.company_id = "company"
    caller.node["department_id"] = "own-team"
    caller._emit_orch = Mock()
    node = {"id": "peer", "role": "google_ads_manager", "name": "Peer"}
    caller._agents = SimpleNamespace(find_in_department=lambda *_: node)
    consulted = SimpleNamespace()

    def run(*args, **kwargs):
        assert consulted._restricted is restricted
        return {"output": "Read the account."}

    consulted.run = run
    factory = Mock(return_value=consulted)
    monkeypatch.setattr(registry, "agent_for", factory)
    monkeypatch.setattr(DepartmentRepository, "get_by_company", lambda *_: [{"id": "other-team", "name": "Marketing"}])
    if cross_department:
        result, _ = caller._consult_department({"department": "Marketing", "role_hint": "google_ads_manager", "question": "Read account"})
    else:
        result, _ = caller._consult_teammate({"role": "google_ads_manager", "question": "Read account"})
    assert result["answer"] == "Read the account."
    assert factory.call_args.args[0] == "company"


def test_account_first_deferral_is_not_cached_after_the_account_is_opened():
    agent = specialist()
    del agent._dispatch_call
    agent._emit_tool_activity = Mock()
    agent._ACCOUNT_EYES = ("account_read",)
    agent._execute_extra = Mock(return_value=({"campaigns": []}, {"type": "account_read"}))
    agent._web_search = Mock(return_value=({"results": "Evidence"}, {"type": "web_searched"}))
    args = {"query": "benchmarks"}
    assert agent._execute("web_search", args, [])[1]["deferred"]
    agent._web_search.assert_not_called()
    agent._execute("account_read", {}, [])
    assert agent._execute("web_search", args, [])[0]["results"] == "Evidence"
    agent._web_search.assert_called_once()


def test_one_time_deferral_can_be_retried_but_success_is_cached():
    agent = specialist()
    agent._dispatch_call.side_effect = [
        ({"not_yet": True}, {"type": "note", "deferred": True}),
        ({"ok": True}, {"type": "approval_created"}),
    ]
    assert agent._execute("request_approval", {}, [])[0]["not_yet"]
    assert agent._execute("request_approval", {}, [])[0]["ok"]
    assert agent._execute("request_approval", {}, [])[0]["ok"]
    assert agent._dispatch_call.call_count == 2


@pytest.mark.parametrize("row", [None, {"id": "task"}])
def test_task_update_only_reports_success_when_a_company_scoped_row_changed(row):
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "company"
    agent._tasks = SimpleNamespace(update=Mock(return_value=row))
    result, action = agent._dispatch_tool("update_task_status", {"task_id": "task", "status": "completed"})
    agent._tasks.update.assert_called_once_with("task", "company", {"status": "done"})
    assert bool(result.get("success")) == bool(row)
    assert action["type"] == ("task_updated" if row else "error")


def test_invalid_task_status_never_reaches_storage():
    agent = CeoAgent.__new__(CeoAgent)
    agent._tasks = SimpleNamespace(update=Mock())
    assert agent._dispatch_tool("update_task_status", {"task_id": "task", "status": "overdue"})[1]["type"] == "error"
    agent._tasks.update.assert_not_called()


class Memory:
    def __init__(self):
        self.rows = {}

    def save(self, company_id, kind, **fields):
        self.rows.setdefault((company_id, kind), []).insert(0, fields)
        return fields

    def get_by_type(self, company_id, kind, limit=1):
        return self.rows.get((company_id, kind), [])[:limit]


@pytest.fixture
def proactive(monkeypatch):
    from app.repositories.suggestion_repository import SuggestionRepository
    from app.services.memory.reflection_service import ReflectionService
    from app.services.company import company_clock
    from app.services.social import digest_delivery
    from app.agents.ceo import agent as ceo_module

    monkeypatch.setattr(SuggestionRepository, "age_out_unanswered", lambda *_: 0)
    monkeypatch.setattr(ReflectionService, "reflect", lambda *_: None)
    monkeypatch.setattr(ceo_module, "_invalidate_snapshot", lambda *_: None)
    monkeypatch.setattr(company_clock, "local_now", lambda *_a, **_k: datetime(2026, 9, 25, 10, tzinfo=timezone.utc))
    service = ProactiveService.__new__(ProactiveService)
    service._memory = Memory()
    service._companies = SimpleNamespace(find_one=lambda **_: {"id": "company", "name": "Acme"})
    service._sweep_comments = lambda *_: {}
    # Written in its parts, from a read of where things stand - what a weekly review has to be to go out.
    service._review = Mock(return_value=(
        "*1. Company summary*\n- I prepared a brief.\n*5. Next week's priorities*\n- Send it.",
        [{"type": "deliverable_created", "title": "Brief"}, {"type": "task_overview_fetched"}]))
    service._ensure_shelf_follow_through = lambda c, d, a: (d, a)
    service._ensure_one_safe_execution = lambda c, d, a: (d, a)
    service._reconcile_did = lambda d, a: d
    service._quiet_day_note = lambda *_: "All clear today."
    service._mark_inbox_shown = Mock()
    delivery = Mock(return_value={"chat": True})
    monkeypatch.setattr(digest_delivery, "deliver", delivery)
    return service, delivery


@pytest.mark.parametrize("weekly", [False, True])
def test_delivery_failure_retries_saved_digest_without_repeating_agent_work(proactive, weekly):
    service, delivery = proactive
    run = service.run_weekly_for_company if weekly else service.run_for_company
    marked = service._already_ran_this_week if weekly else service._already_ran_today
    delivery.return_value = {"chat": False, "in_app": False, "refs": {"diagnostic": "not delivery"}}
    assert run("company")["delivery_failed"]
    assert not marked("company")
    service._mark_inbox_shown.assert_not_called()
    delivery.return_value = {"in_app": True}
    assert run("company")["retried_delivery"]
    assert marked("company")
    assert run("company")["skipped"]
    assert service._review.call_count == 1
    assert delivery.call_count == 2
    assert delivery.call_args_list[0].args[2] == delivery.call_args_list[1].args[2]
    if not weekly:
        service._mark_inbox_shown.assert_called_once()


@pytest.mark.parametrize("weekly", [False, True])
def test_empty_failed_reviews_never_become_all_clear_and_have_a_retry_limit(proactive, weekly):
    service, delivery = proactive
    service._review.return_value = ("", [])
    run = service.run_weekly_for_company if weekly else service.run_for_company
    for _ in range(3):
        assert run("company")["review_failed"]
    assert run("company")["skipped"]
    assert service._review.call_count == 3
    delivery.assert_not_called()


def test_weekly_truncation_is_not_delivered_or_marked_complete(proactive):
    service, delivery = proactive
    service._review.return_value = ("That took more steps than expected. Continue?", [{"type": "tasks_fetched"}])
    assert service.run_weekly_for_company("company")["review_failed"]
    assert not service._already_ran_this_week("company")
    delivery.assert_not_called()


def test_empty_response_after_reads_is_not_an_all_clear(proactive):
    service, delivery = proactive
    service._review.return_value = ("", [{"type": "tasks_fetched"}])
    assert service.run_for_company("company")["empty_run"]
    assert not service._already_ran_today("company")
    delivery.assert_not_called()


def test_force_after_success_runs_a_fresh_review(proactive):
    service, _ = proactive
    assert service.run_for_company("company")["posted"]
    assert service.run_for_company("company", force=True)["posted"]
    assert service._review.call_count == 2


def test_failed_quiet_delivery_is_retried_without_a_fresh_review(proactive):
    service, delivery = proactive
    service._review.return_value = ("NOTHING_TO_REPORT", [{"type": "tasks_fetched"}])
    delivery.return_value = {}
    assert service.run_for_company("company")["delivery_failed"]
    delivery.return_value = {"email": True}
    assert service.run_for_company("company")["retried_delivery"]
    assert service._review.call_count == 1
    service._mark_inbox_shown.assert_not_called()


def test_weekly_sweep_uses_each_company_local_friday_and_morning(proactive, monkeypatch):
    from app.services.company import company_clock
    service, _ = proactive
    service._companies.get_all = lambda: [{"id": "thursday"}, {"id": "early"}, {"id": "friday"}]
    service._enabled = lambda _: True
    clocks = {"thursday": datetime(2026, 9, 24, 23), "early": datetime(2026, 9, 25, 8), "friday": datetime(2026, 9, 25, 10)}
    monkeypatch.setattr(company_clock, "local_now", lambda cid, **_: clocks[cid])
    service.run_weekly_for_company = Mock(return_value={"posted": True})
    assert service.run_weekly_for_all_companies()["posted"] == 1
    service.run_weekly_for_company.assert_called_once_with("friday", company={"id": "friday"})


def test_week_marker_follows_the_company_at_a_utc_week_boundary(monkeypatch):
    from app.services.company import company_clock
    monkeypatch.setattr(company_clock, "local_now", lambda cid: datetime(2026, 9, 27, 23) if cid == "west" else datetime(2026, 9, 28, 10))
    service = ProactiveService.__new__(ProactiveService)
    assert service._this_week("west") == "2026-W39"
    assert service._this_week("east") == "2026-W40"
