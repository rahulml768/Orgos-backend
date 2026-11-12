"""Signup follow-up work uses the configured provider and survives normal overlap.

All repositories, crawlers, model calls, email delivery and timers are replaced. These
tests never use the developer's database, mailbox or provider credentials.
"""
import json
import threading
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.services.company.onboarding_service import OnboardingService


def test_completion_without_active_department_does_not_flip_flag_or_start_plan():
    service = OnboardingService.__new__(OnboardingService)
    service._dept_repo = SimpleNamespace(get_by_company=lambda company: [])
    service._company_repo = MagicMock()
    from app.core.exceptions import BadRequestException
    with patch("threading.Thread") as worker, patch(
            "app.services.company.growth_plan_service.start") as plan:
        with pytest.raises(BadRequestException, match="Install at least one"):
            service.complete_onboarding("03d12d5c-0da0-49c1-aef7-82ebae89d7af")
    assert not service._company_repo.update.called and not worker.called and not plan.called


def test_selected_team_completes_and_returns_its_single_plan_thread():
    service = OnboardingService.__new__(OnboardingService)
    service._dept_repo = SimpleNamespace(get_by_company=lambda company: [{"name": "Marketing"}])
    service._company_repo = MagicMock()
    service._company_repo.update.return_value = {"id": "03d12d5c-0da0-49c1-aef7-82ebae89d7af", "onboarding_completed": True}
    with patch("threading.Thread"), patch(
            "app.services.company.growth_plan_service.start", return_value="same-plan"):
        result = service.complete_onboarding("03d12d5c-0da0-49c1-aef7-82ebae89d7af")
    assert result["onboarding_completed"] is True and result["plan_session_id"] == "same-plan"


@pytest.fixture(autouse=True)
def clean_background_state():
    OnboardingService._research_running.clear()
    OnboardingService._welcome_timers.clear()
    yield
    for timer in OnboardingService._welcome_timers.values():
        timer.cancel()
    OnboardingService._research_running.clear()
    OnboardingService._welcome_timers.clear()


def _research_mocks(stack, ceo):
    stack.enter_context(patch("app.agents.ceo.agent.CeoAgent", return_value=ceo))
    stack.enter_context(patch.object(OnboardingService, "_research_gaps",
                                  return_value={"knowledge": True, "competitors": []}))
    stack.enter_context(patch("app.services.memory.company_knowledge_service.refresh",
                             return_value={"ok": True}))
    stack.enter_context(patch.object(OnboardingService, "_ensure_brand_visuals"))
    stack.enter_context(patch.object(OnboardingService, "_ensure_brand_strategy"))
    stack.enter_context(patch("app.services.company.product_understanding_service.derive"))
    stack.enter_context(patch("app.services.content.competitor_intake.ask_for_competitors"))
    stack.enter_context(patch("app.repositories.department_repository.DepartmentRepository.get_by_company",
                             return_value=[{"name": "Marketing"}]))
    return stack.enter_context(patch.object(OnboardingService, "_send_welcome_with_retry"))


def test_overlapping_signup_completion_reads_once_then_sets_voice_and_rechecks_welcome():
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    ceo = MagicMock()
    calls = []

    def crawl(args):
        calls.append("crawl")
        entered.set()
        assert release.wait(3)
        return {"success": True}, {}

    ceo._analyze_website.side_effect = crawl
    with ExitStack() as stack:
        welcome = _research_mocks(stack, ceo)
        welcome.side_effect = lambda cid, **told: (calls.append("welcome"), finished.set())
        voice = stack.enter_context(patch.object(OnboardingService, "_ensure_brand_voice",
                                                 side_effect=lambda cid: calls.append("voice")))
        OnboardingService._kickoff_profile_research("co-1", website="https://acme.example", competitors=[])
        assert entered.wait(3)
        try:
            OnboardingService._kickoff_profile_research("co-1", website="https://acme.example", competitors=[])
            # Marketing can install while research is running; it must not write from
            # the old, incomplete strategy before that research releases the lock.
            assert ceo._analyze_website.call_count == 1
            assert not voice.called
        finally:
            release.set()
        assert finished.wait(3)
        assert calls == ["crawl", "voice", "welcome"]
        # ...and the welcome is told the reading is over, so an unreadable site is not
        # waited on for ever.
        welcome.assert_called_once_with("co-1", research_done=True)
        assert "co-1" not in OnboardingService._research_running


def test_failed_thread_start_releases_research_claim_so_completion_can_retry():
    with patch("threading.Thread") as worker:
        worker.return_value.start.side_effect = RuntimeError("thread could not start")
        OnboardingService._kickoff_profile_research("co-2", website="https://acme.example", competitors=[])
    assert "co-2" not in OnboardingService._research_running


def test_voice_install_defers_to_already_claimed_research():
    OnboardingService._research_running.add("co-3")
    with patch("threading.Thread") as worker, \
         patch.object(OnboardingService, "_ensure_brand_voice") as voice:
        worker.side_effect = lambda target, daemon: SimpleNamespace(start=target)
        OnboardingService._kickoff_brand_voice("co-3")
        voice.assert_not_called()


def _welcome_database(company):
    db = MagicMock()
    query = db.table.return_value
    query.select.return_value = query
    query.update.return_value = query
    query.eq.return_value = query
    query.maybe_single.return_value = query
    query.execute.return_value = SimpleNamespace(data=company)
    return db


def test_research_before_owner_completion_never_sends_welcome():
    db = _welcome_database({"owner_id": "owner-1", "onboarding_completed": False})
    with patch("app.db.client.supabase", db), \
         patch("app.core.email.send_welcome_email") as send:
        assert OnboardingService()._send_welcome_once("co-4") is True
        send.assert_not_called()


def test_working_research_holds_email_and_ready_recheck_persists_sent_flag():
    db = _welcome_database({"name": "Acme", "owner_id": "owner-1", "onboarding_completed": True})
    ready = {"status": "ready", "facts": [{"label": "Product", "value": "Inventory", "stated": True}]}
    with patch("app.db.client.supabase", db), \
         patch("app.repositories.user_repository.UserRepository.get_by_user_id",
               return_value={"email": "owner@example.com", "first_name": "Rahul"}), \
         patch("app.services.company.onboarding_learned_service.learned",
               side_effect=[{"status": "working"}, ready]), \
         patch("app.core.email.send_welcome_email", return_value=True) as send:
        service = OnboardingService()
        assert service._send_welcome_once("co-5") is False
        send.assert_not_called()
        assert service._send_welcome_once("co-5") is True
        send.assert_awaited_once_with("owner@example.com", "Rahul", company_name="Acme", learned=ready,
                                     company_id="co-5")
        db.table.return_value.update.assert_called_once_with({"welcome_email_sent": True})


def test_saved_welcome_receipt_prevents_duplicate_send():
    db = _welcome_database({"owner_id": "owner-1", "onboarding_completed": True, "welcome_email_sent": True})
    with patch("app.db.client.supabase", db), \
         patch("app.core.email.send_welcome_email") as send:
        assert OnboardingService()._send_welcome_once("co-6") is True
        send.assert_not_called()


def test_overlapping_welcome_callbacks_send_once_and_read_the_durable_flag_again():
    entered, release = threading.Event(), threading.Event()
    company = {"name": "Acme", "owner_id": "owner-1", "onboarding_completed": True}
    db = _welcome_database(company)
    query = db.table.return_value
    updates = {}

    def update(payload):
        updates.update(payload)
        return query

    def execute():
        company.update(updates)
        return SimpleNamespace(data=company.copy())

    query.update.side_effect = update
    query.execute.side_effect = execute
    results = []

    async def send(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return True

    service = OnboardingService()
    with patch("app.db.client.supabase", db), \
         patch("app.repositories.user_repository.UserRepository.get_by_user_id",
               return_value={"email": "owner@example.com", "first_name": "Rahul"}), \
         patch("app.services.company.onboarding_learned_service.learned", return_value={"status": "ready"}), \
         patch("app.core.email.send_welcome_email", side_effect=send) as provider:
        first = threading.Thread(target=lambda: results.append(service._send_welcome_once("co-9")))
        second = threading.Thread(target=lambda: results.append(service._send_welcome_once("co-9")))
        first.start()
        assert entered.wait(3)
        second.start()
        try:
            assert provider.call_count == 1
        finally:
            release.set()
            first.join(3)
            second.join(3)
        assert not first.is_alive() and not second.is_alive()
        assert results == [True, True]
        assert provider.await_count == 1
        assert company["welcome_email_sent"] is True


def test_unknown_research_does_not_claim_to_have_read_the_company():
    db = _welcome_database({"owner_id": "owner-1", "onboarding_completed": True})
    with patch("app.db.client.supabase", db), \
         patch("app.repositories.user_repository.UserRepository.get_by_user_id", return_value={"email": "owner@example.com"}), \
         patch("app.services.company.onboarding_learned_service.learned", return_value={"status": "unknown"}), \
         patch("app.core.email.send_welcome_email") as send:
        assert OnboardingService()._send_welcome_once("co-10") is False
        send.assert_not_called()


def test_temporary_mail_failure_gets_bounded_retries_and_completion_cancels_pending_timer():
    timers = []

    def make_timer(delay, callback):
        timer = MagicMock()
        timer.delay, timer.callback = delay, callback
        timers.append(timer)
        return timer

    service = OnboardingService()
    with patch.object(service, "_send_welcome_once", side_effect=[False, False, True]) as send, \
         patch("threading.Timer", side_effect=make_timer):
        service._send_welcome_with_retry("co-7")
        assert timers[0].delay == 30
        timers[0].callback()
        assert timers[1].delay == 120
        service._send_welcome_with_retry("co-7")
        timers[1].cancel.assert_called_once()
        assert "co-7" not in OnboardingService._welcome_timers
        assert send.call_count == 3


def test_repeated_failure_exhausts_retry_budget_without_infinite_timer_chain():
    service = OnboardingService()
    with patch.object(service, "_send_welcome_once", return_value=False), \
         patch("threading.Timer") as timer:
        service._send_welcome_with_retry("co-8", attempt=2)
        timer.assert_not_called()


def test_recommendation_calls_primary_provider_and_returns_every_template_once():
    result = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({
        "recommended": ["Sales", "Sales", "Unknown", "Marketing"]
    })))])
    with patch("app.agents.ceo.agent._llm_call_resilient", return_value=result) as model:
        ranked = OnboardingService().recommend_departments("Acme", "Inventory SaaS", "10", ["Marketing", "Sales", "Finance"])
    assert ranked == ["Sales", "Marketing", "Finance"]
    model.assert_called_once()
    assert model.call_args.kwargs["response_format"] == {"type": "json_object"}
    assert "Inventory SaaS" in model.call_args.kwargs["messages"][0]["content"]


def test_unavailable_model_preserves_all_departments_in_fallback_order():
    with patch("app.agents.ceo.agent._llm_call_resilient", side_effect=RuntimeError("provider down")):
        assert OnboardingService().recommend_departments("Acme", "SaaS", "10", ["Sales", "Marketing"]) == ["Sales", "Marketing"]
