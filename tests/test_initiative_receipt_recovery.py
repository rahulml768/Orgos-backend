"""A failed commit or report retries durable work instead of executing employees again."""
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.repositories import initiative_repository, department_repository
from app.services.company import initiative_runner as mod
from app.services.company import initiative_step_receipts as receipts
from app.services.company.guardrail_service import GuardrailService


COMPANY = {"id": "co", "timezone": "UTC"}
CLAIM_AT = "2026-10-06T00:00:00+00:00"
RECEIPT_AT = "2026-10-06T00:05:00+00:00"
STEP = {"id": "step", "initiative_id": "plan", "owner": "Sales", "team": "Sales",
        "title": "Prepare a prospect brief", "status": "in_progress", "updated_at": CLAIM_AT,
        "claim_updated_at": CLAIM_AT}
RESULT = {"status": "done", "summary": "The brief is ready.",
          "team": {"sections": "The actual prospect brief, preserved through outages.",
                   "files": [{"id": "artifact", "name": "brief.txt"}]}}
APPROVALS = [{"id": "approval", "title": "Review the brief"}]


class _Store:
    def __init__(self):
        self.row = None
        self.amend_failure = None

    def save(self, company, step, result, approvals, all_steps):
        if not self.row:
            self.row = {"id": "receipt", "company_id": company["id"], "kind": receipts.KIND,
                        "outcome": "prepared", "created_at": RECEIPT_AT,
                        "payload": deepcopy({"step": step, "result": result, "approvals": approvals,
                                             "all_steps": all_steps, "report_status": "pending"})}
        return deepcopy(self.row)

    def pending(self, company_id):
        assert company_id == COMPANY["id"]
        return [deepcopy(self.row)] if self.row and self.row["outcome"] in (
            "prepared", "committed") else []

    def amend(self, receipt, company_id, *, status, delivery=None, note=""):
        assert company_id == self.row["company_id"]
        if self.amend_failure == status:
            raise OSError("receipt state write unavailable")
        transitions = {"prepared": {"committed", "superseded"},
                       "committed": {"reported", "superseded"}, "reported": set(),
                       "superseded": set()}
        before = self.row["outcome"]
        if before != status and status not in transitions[before]:
            raise receipts.ReceiptWriteFailed(f"Cannot move receipt from {before} to {status}")
        self.row["outcome"] = status
        self.row["payload"]["report_status"] = status if status in (
            "reported", "superseded") else "pending"
        if delivery is not None:
            self.row["payload"]["delivery"] = deepcopy(delivery)
        return deepcopy(self.row)


class _Repository:
    def __init__(self):
        self.current = deepcopy(STEP)
        self.commit_failure = False
        self.status_writes = []
        self.claim_calls = []

    def get_step(self, step_id, company_id):
        assert (step_id, company_id) == (STEP["id"], COMPANY["id"])
        return deepcopy(self.current)

    def set_step_status(self, step_id, company_id, status, blocked_reason=None, *,
                        claimed_at=None, completed_at=None):
        self.status_writes.append({"status": status, "claimed_at": claimed_at,
                                   "completed_at": completed_at})
        if self.commit_failure:
            return None
        assert self.current["status"] == "in_progress"
        assert self.current["updated_at"] == claimed_at
        self.current.update(status=status, updated_at=completed_at)
        return deepcopy(self.current)

    def all_active_steps(self, company_id):
        return [deepcopy(self.current)]

    def claim_step(self, *a, **kw):
        self.claim_calls.append((a, kw))
        raise AssertionError("A durable receipt must recover without a fresh team claim")


@pytest.fixture
def runtime(monkeypatch):
    runner, store, repo = mod.InitiativeRunner(), _Store(), _Repository()
    monkeypatch.setattr(initiative_repository, "InitiativeRepository", lambda: repo)
    monkeypatch.setattr(receipts, "save", store.save)
    monkeypatch.setattr(receipts, "pending", store.pending)
    monkeypatch.setattr(receipts, "amend", store.amend)
    monkeypatch.setattr(receipts, "note_attempt", lambda row, cid: row)
    monkeypatch.setattr(GuardrailService, "get_guardrails", lambda *a: {"monitoring_enabled": True})
    monkeypatch.setattr(department_repository.DepartmentRepository, "get_by_company", lambda *a: [
        {"name": "Sales", "status": "active"}])
    monkeypatch.setattr(runner, "_approvals_since", lambda *a: APPROVALS)
    monkeypatch.setattr(runner, "_run_team", lambda *a, **kw: (_ for _ in ()).throw(
        AssertionError("Receipt recovery must not run the team again")))
    delivered = []
    def tell(company, step, result, approvals, all_steps):
        delivered.append(deepcopy({"step": step, "result": result,
                                    "approvals": approvals, "all_steps": all_steps}))
        return {"chat": True}
    monkeypatch.setattr(runner, "_tell", tell)
    return SimpleNamespace(runner=runner, store=store, repo=repo, delivered=delivered, tell=tell)


def _finish(runtime):
    return runtime.runner._save_and_finish(COMPANY, STEP, RESULT, [STEP],
                                            datetime.now(timezone.utc))


def test_precommit_outage_preserves_receipt_and_prevents_team_rerun(runtime):
    runtime.repo.commit_failure = True
    assert _finish(runtime) == "failed"
    assert runtime.store.row["outcome"] == "prepared"
    assert runtime.store.row["payload"]["result"] == RESULT
    assert runtime.repo.current["status"] == "in_progress"
    assert not runtime.delivered
    assert runtime.runner.run_for_company("co", company=COMPANY) == {
        "done": 0, "blocked": 0, "failed": 1}
    assert not runtime.repo.claim_calls


@pytest.mark.parametrize("raises", [False, True])
def test_postcommit_delivery_outage_retries_saved_work_without_team_rerun(runtime, monkeypatch, raises):
    def down(*args):
        if raises:
            raise OSError("chat unavailable")
        return {"chat": False, "email": True}
    monkeypatch.setattr(runtime.runner, "_tell", down)
    assert _finish(runtime) == "failed"
    assert runtime.repo.current["status"] == "done"
    assert runtime.store.row["outcome"] == "committed"
    assert runtime.store.row["payload"]["report_status"] == "pending"
    monkeypatch.setattr(runtime.runner, "_tell", runtime.tell)
    assert runtime.runner.run_for_company("co", company=COMPANY) == {
        "done": 1, "blocked": 0, "failed": 0}
    assert runtime.delivered[0]["result"] == RESULT
    assert runtime.delivered[0]["approvals"] == APPROVALS
    assert runtime.delivered[0]["step"]["report_id"] == "receipt"
    assert len(runtime.repo.status_writes) == 1
    assert runtime.store.row["outcome"] == "reported"


def test_superseded_claim_never_delivers_or_overwrites_new_worker(runtime):
    receipt = runtime.store.save(COMPANY, STEP, RESULT, APPROVALS, [STEP])
    runtime.repo.current["updated_at"] = "2026-10-06T00:10:00+00:00"
    assert runtime.runner._finish_receipt(COMPANY, receipt) == "superseded"
    assert runtime.store.row["outcome"] == "superseded"
    assert not runtime.delivered and not runtime.repo.status_writes


def test_recovered_completion_uses_receipt_creation_time(runtime):
    runtime.repo.commit_failure = True
    assert _finish(runtime) == "failed"
    runtime.repo.commit_failure = False
    assert runtime.runner.run_for_company("co", company=COMPANY)["done"] == 1
    assert runtime.repo.status_writes[-1] == {
        "status": "done", "claimed_at": CLAIM_AT, "completed_at": RECEIPT_AT}
    assert runtime.repo.current["updated_at"] == RECEIPT_AT


def test_committed_step_recovers_when_receipt_commit_acknowledgement_failed(runtime):
    runtime.store.amend_failure = "committed"
    assert _finish(runtime) == "failed"
    assert runtime.repo.current["status"] == "done"
    assert runtime.store.row["outcome"] == "prepared"
    runtime.store.amend_failure = None
    assert runtime.runner.run_for_company("co", company=COMPANY)["done"] == 1
    assert len(runtime.repo.status_writes) == 1
    assert len(runtime.delivered) == 1


def test_reported_receipt_is_idempotent_and_never_delivers_again(runtime):
    assert _finish(runtime) == "done"
    reported = deepcopy(runtime.store.row)
    assert runtime.runner._finish_receipt(COMPANY, reported) == "done"
    assert len(runtime.delivered) == 1
    assert len(runtime.repo.status_writes) == 1
    assert runtime.store.row == reported


def test_report_outage_does_not_starve_another_departments_due_work(runtime, monkeypatch):
    runtime.store.save(COMPANY, STEP, RESULT, APPROVALS, [STEP])
    runtime.repo.commit_failure = True
    other = {"id": "other", "owner": "Marketing", "team": "Marketing", "status": "pending"}
    crashed = {**STEP, "updated_at": "2020-01-01T00:00:00+00:00"}
    monkeypatch.setattr(runtime.repo, "all_active_steps", lambda *a: [crashed, other])
    monkeypatch.setattr(runtime.repo, "claim_step", lambda *a, **kw: {"updated_at": CLAIM_AT})
    monkeypatch.setattr(department_repository.DepartmentRepository, "get_by_company", lambda *a: [
        {"name": "Sales", "status": "active"}, {"name": "Marketing", "status": "active"}])
    worked = []
    monkeypatch.setattr(runtime.runner, "_work", lambda company, step, all_steps:
                        worked.append(step["id"]) or "done")
    result = runtime.runner.run_for_company("co", company=COMPANY)
    assert result == {"done": 1, "blocked": 0, "failed": 1}
    assert worked == ["other"]


def test_delivery_check_reads_actual_acceptance_criteria(monkeypatch):
    import json
    from app.services.outreach import public_contacts
    seen = {}
    def ask(system, user):
        seen.update(system=system, context=json.loads(user))
        return {"delivered": "the_work", "missing": []}
    monkeypatch.setattr(public_contacts, "_ask", ask)
    brief = "What: classify saved accounts\nDone when: a qualified vs unqualified list is produced"
    assert mod.what_was_delivered({**STEP, "brief": brief}, RESULT["team"], [])[
        "delivered"] == "the_work"
    assert seen["context"]["brief"] == brief
    assert "Do not invent extra prerequisites" in seen["system"]


@pytest.mark.parametrize("missing", [1, {}, True])
def test_malformed_judge_missing_cannot_certify_completion(monkeypatch, missing):
    from app.services.outreach import public_contacts
    monkeypatch.setattr(public_contacts, "_ask", lambda *a: {"delivered": "the_work", "missing": missing})
    assert mod.what_was_delivered(STEP, RESULT["team"], [])["unchecked"] is True


def test_judge_string_missing_is_one_requirement(monkeypatch):
    from app.services.outreach import public_contacts
    monkeypatch.setattr(public_contacts, "_ask", lambda *a: {
        "delivered": "part", "missing": "The last paragraph"})
    assert mod.what_was_delivered(STEP, RESULT["team"], [])["missing"] == ["The last paragraph"]


def test_judge_exception_keeps_the_employee_work(runtime, monkeypatch):
    monkeypatch.setattr(runtime.runner, "_run_team", lambda *a: deepcopy(RESULT))
    monkeypatch.setattr(runtime.runner, "_made_good", lambda *a: (_ for _ in ()).throw(
        TypeError("malformed delivery check")))
    assert runtime.runner._work(COMPANY, STEP, [STEP]) == "failed"
    assert runtime.store.row["payload"]["result"]["team"] == RESULT["team"]
    assert runtime.repo.current["status"] == "blocked"


def test_blocked_correction_keeps_both_runs_work_and_actual_dependency(monkeypatch):
    runner = mod.InitiativeRunner()
    verdict_calls = []
    def verdict(*args):
        verdict_calls.append(args)
        return {"delivered": "stopped_short", "missing": ["Research the remaining accounts"]}
    monkeypatch.setattr(mod, "what_was_delivered", verdict)
    monkeypatch.setattr(runner, "_approvals_since", lambda *a: [])
    monkeypatch.setattr(runner, "_run_team", lambda *a, **kw: {
        "status": "blocked", "summary": "Research found that the company directory needs a login.",
        "needs_founder": "Connect the directory account.",
        "team": {"makers": ["researcher"], "sections": "Two more accounts were researched.",
                 "files": [{"id": "second-file"}]}})
    result = runner._made_good(COMPANY, STEP, [STEP], RESULT, datetime.now(timezone.utc))
    assert result["status"] == "blocked"
    assert result["needs_founder"] == "Connect the directory account."
    assert result["summary"] == "Research found that the company directory needs a login."
    assert RESULT["team"]["sections"] in result["team"]["sections"]
    assert "Two more accounts were researched." in result["team"]["sections"]
    assert result["team"]["files"] == RESULT["team"]["files"] + [{"id": "second-file"}]
    assert len(verdict_calls) == 1


@pytest.fixture
def chat_delivery(monkeypatch):
    from app.repositories import chat_repository, briefing_repository
    from app.services.social import digest_delivery
    from app.core import email as email_service

    state = SimpleNamespace(messages={}, chats_created=0, message_creates=0,
                            briefings=[], emails=[], whatsapp=[], fail_after_message_save=False)
    session = {"id": "initiative-chat", "company_id": COMPANY["id"]}

    class Sessions:
        def find_by_external_ref(self, company_id, ref):
            assert company_id == COMPANY["id"] and ref == "initiative:plan"
            return session

        def create_session(self, *a, **kw):
            state.chats_created += 1
            return session

    class Messages:
        def get_by_id(self, message_id):
            return deepcopy(state.messages.get(message_id))

        def create(self, row):
            state.message_creates += 1
            assert row["session_id"] == session["id"]
            if row["id"] in state.messages:
                raise RuntimeError("duplicate message primary key")
            state.messages[row["id"]] = deepcopy(row)
            if state.fail_after_message_save:
                raise OSError("response lost after message was saved")
            return deepcopy(row)

        def add(self, *a, **kw):
            raise AssertionError("A recovery report must use its durable message id")

    class Briefings:
        def save(self, *a, **kw):
            state.briefings.append((a, kw))
            return {"id": "briefing"}

    async def email(*a, **kw):
        state.emails.append((a, kw))
        return True

    def whatsapp(*a, **kw):
        state.whatsapp.append((a, kw))

    monkeypatch.setattr(chat_repository, "ChatSessionRepository", Sessions)
    monkeypatch.setattr(chat_repository, "ChatMessageRepository", Messages)
    monkeypatch.setattr(briefing_repository, "BriefingRepository", Briefings)
    monkeypatch.setattr(digest_delivery, "owner_email", lambda *a: "owner@example.test")
    monkeypatch.setattr(digest_delivery, "_to_whatsapp", whatsapp)
    monkeypatch.setattr(email_service, "send_digest_email", email)
    return state


def test_report_acknowledgement_outage_does_not_duplicate_chat_or_notifications(
        runtime, chat_delivery, monkeypatch):
    company = {**COMPANY, "owner_id": "owner"}
    # Use the real runner -> digest path with fake storage and every external channel
    # mocked. The receipt acknowledgement fails after its output was already delivered.
    monkeypatch.setattr(runtime.runner, "_tell", mod.InitiativeRunner._tell.__get__(runtime.runner))
    runtime.store.amend_failure = "reported"
    assert runtime.runner._save_and_finish(company, STEP, RESULT, [STEP],
                                            datetime.now(timezone.utc)) == "failed"
    assert runtime.store.row["outcome"] == "committed"
    assert RESULT["team"]["sections"] in chat_delivery.messages["receipt"]["content"]
    assert len(chat_delivery.briefings) == len(chat_delivery.emails) == len(chat_delivery.whatsapp) == 1
    runtime.store.amend_failure = None
    assert runtime.runner.run_for_company("co", company=company)["done"] == 1
    assert runtime.store.row["outcome"] == "reported"
    assert chat_delivery.message_creates == 1
    assert len(chat_delivery.briefings) == len(chat_delivery.emails) == len(chat_delivery.whatsapp) == 1


def test_message_write_with_lost_response_recovers_by_its_primary_key(chat_delivery):
    from app.services.social import digest_delivery
    chat_delivery.fail_after_message_save = True
    session_id = digest_delivery.open_chat_thread(
        "co", RESULT["team"]["sections"], title="Plan", ref="initiative:plan", message_id="receipt")
    assert session_id == "initiative-chat"
    assert chat_delivery.message_creates == 1
    assert chat_delivery.messages["receipt"]["content"] == RESULT["team"]["sections"]


def test_existing_report_returns_delivery_without_another_chat_write(chat_delivery, monkeypatch):
    from app.services.social import digest_delivery
    chat_delivery.messages["receipt"] = {"id": "receipt", "session_id": "initiative-chat"}
    monkeypatch.setattr(digest_delivery, "open_chat_thread", lambda *a, **kw: (_ for _ in ()).throw(
        AssertionError("Previously delivered report must not open another thread")))
    delivery = digest_delivery.deliver(
        "co", {**COMPANY, "owner_id": "owner"}, "Returned work", header="", subject="Plan",
        kind="initiative", subject_id="plan", broadcast=False, chat_message_id="receipt")
    assert delivery["chat"] is True
    assert delivery["refs"]["chat"]["session_id"] == "initiative-chat"
    assert chat_delivery.message_creates == 0
    assert not chat_delivery.briefings and not chat_delivery.emails and not chat_delivery.whatsapp


def test_concurrent_report_insert_only_notifies_once(chat_delivery, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, local
    from app.repositories import chat_repository
    from app.services.social import digest_delivery
    original = chat_repository.ChatMessageRepository.get_by_id
    state, first_read, second_read = local(), Barrier(2), Barrier(2)
    def concurrent_missing(self, message_id):
        count = getattr(state, "reads", 0)
        state.reads = count + 1
        if count < 2:
            (first_read if count == 0 else second_read).wait(timeout=5)
            return None
        return original(self, message_id)
    monkeypatch.setattr(chat_repository.ChatMessageRepository, "get_by_id", concurrent_missing)
    def publish():
        return digest_delivery.deliver("co", {**COMPANY, "owner_id": "owner"}, "Returned work",
            header="", subject="Plan", kind="initiative", subject_id="plan",
            broadcast=False, chat_message_id="receipt")
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(publish), pool.submit(publish)]
        results = [future.result(timeout=10) for future in futures]
    assert all(result["chat"] for result in results)
    assert len(chat_delivery.messages) == 1
    assert len(chat_delivery.briefings) == len(chat_delivery.emails) == len(chat_delivery.whatsapp) == 1
