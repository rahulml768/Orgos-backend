"""Sales must distinguish preparation, delivery, and work that still needs retrying."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.repositories.department_signal_repository import handled_subjects
from app.services.departments.outcomes import follow_up_state, outreach_sent
from app.services.departments.weekly import week_numbers
from app.services.workflow.approval_service import ApprovalService

NOW = datetime(2026, 10, 7, 12, tzinfo=timezone.utc)
PAYLOAD = {"company_id": "co", "lead_id": "lead", "to": "jo@acme.example",
           "subject": "Hello", "body": "Shall we talk?", "approval_id": "approval"}


class Query:
    def __init__(self, rows=None, error=None):
        self.rows = rows or []
        self.error = error
        self.filters = []

    def select(self, *args):
        return self

    def eq(self, key, value):
        self.filters.append((key, value))
        return self

    def ilike(self, key, value):
        return self.eq(key, value)

    def limit(self, *args):
        return self

    def execute(self):
        if self.error:
            raise self.error
        return SimpleNamespace(data=self.rows)


@pytest.fixture
def execution(monkeypatch):
    from app.repositories import lead_repository, conversation_repository
    from app.services.integrations import integration_action_service

    state = {"lead": {"id": "lead", "email": PAYLOAD["to"], "status": "qualified"},
             "sent": [], "messages": [], "touched": [], "stages": [], "updates": []}

    class Leads:
        @property
        def _db(self):
            return SimpleNamespace(table=lambda name: Query(
                [state["lead"]] if state["lead"] else [], state.get("read_error")))

        def update(self, lid, cid, fields):
            state["updates"].append(fields)
            return fields

        def advance_stage(self, lid, cid, stage, **kwargs):
            state["stages"].append(stage)
            return {"ok": True}

    class Conversations:
        def for_lead(self, *args, **kwargs):
            return {"id": "thread"}

        def touch(self, *args, **kwargs):
            state["touched"].append(args)
            return {"id": "thread"}

    class Messages:
        def record(self, *args, **kwargs):
            state["messages"].append(kwargs)
            return None if state.get("tracking_failed") else {"id": "message"}

    class Sender:
        async def execute(self, *args, **kwargs):
            state["sent"].append(args)
            return {"success": not state.get("send_failed"), "error": "Disconnected"}

    monkeypatch.setattr(lead_repository, "LeadRepository", Leads)
    monkeypatch.setattr(conversation_repository, "ConversationRepository", Conversations)
    monkeypatch.setattr(conversation_repository, "MessageRepository", Messages)
    monkeypatch.setattr(integration_action_service, "IntegrationActionService", Sender)
    return ApprovalService.__new__(ApprovalService), state


@pytest.mark.parametrize("patch", [
    {"do_not_contact": True}, {"email_verified": False}, {"status": "lost"},
    {"status": "won"}, {"email": "someone-else@acme.example"},
])
def test_changed_lead_is_checked_again_when_an_old_approval_is_executed(execution, patch):
    service, state = execution
    state["lead"].update(patch)
    assert service._execute_outreach_email(PAYLOAD)["status"] == "not_sent"
    assert service._execute_outreach_sequence({**PAYLOAD, "provider": "instantly",
                                               "campaign_id": "campaign"})["status"] == "not_added"
    assert state["sent"] == [] and state["messages"] == []


def test_unknown_status_and_wrong_workspace_cannot_release_an_approval(execution):
    service, state = execution
    state["read_error"] = RuntimeError("database unavailable")
    assert service._execute_outreach_email(PAYLOAD)["status"] == "not_sent"
    del state["read_error"]
    state["lead"] = None
    assert service._execute_outreach_email(PAYLOAD)["status"] == "not_sent"
    assert state["sent"] == []


def test_successful_send_records_the_thread_and_stage(execution):
    service, state = execution
    result = service._execute_outreach_email(PAYLOAD)
    assert result["status"] == "sent" and result["tracking_warnings"] == []
    assert state["stages"] == ["contacted"]
    assert state["messages"][0]["provider_message_id"] == "approval:approval"
    assert state["messages"][0]["body"] == PAYLOAD["body"]
    assert state["touched"] and state["updates"][0]["last_touch_at"]


def test_followup_preserves_a_later_stage_and_send_failure_records_no_delivery(execution):
    service, state = execution
    state["lead"]["status"] = "meeting"
    assert service._execute_outreach_email(PAYLOAD)["status"] == "sent"
    assert state["stages"] == []
    state["messages"].clear()
    state["send_failed"] = True
    assert service._execute_outreach_email(PAYLOAD)["status"] == "not_sent"
    assert state["messages"] == []


def test_tracking_failure_is_reported_without_claiming_delivery_failed(execution):
    service, state = execution
    state["tracking_failed"] = True
    result = service._execute_outreach_email(PAYLOAD)
    assert result["status"] == "sent" and result["tracking_warnings"]
    assert len(state["sent"]) == 1


def test_sequence_enrollment_does_not_claim_an_email_was_sent(execution, monkeypatch):
    from app.services.outreach.outreach_send_service import OutreachSendService

    async def push(*args, **kwargs):
        return {"success": True}

    monkeypatch.setattr(OutreachSendService, "push_to_sequence", push)
    service, state = execution
    result = service._execute_outreach_sequence({**PAYLOAD, "provider": "instantly",
                                                 "campaign_id": "campaign"})
    assert result["status"] == "added_to_campaign"
    assert state["stages"] == [] and state["updates"] == []


def test_weekly_report_requires_delivery_evidence():
    rows = [{"type": "outreach_email", "status": status, "created_at": NOW.isoformat(),
             "payload": {"lead_id": str(i), **payload}}
            for i, (status, payload) in enumerate([
                ("approved", {}),
                ("approved", {"execution_result": {"status": "not_sent"}}),
                ("approved", {"execution_result": {"status": "sent"}}),
                ("sent", {}),
            ])]
    assert [outreach_sent(row) for row in rows] == [False, False, True, True]
    assert [follow_up_state(row) for row in rows] == ["approved", "send failed", "sent", "sent"]
    assert week_numbers([], rows, NOW, 5)["emails"]["sent"] == 2


def test_failed_and_interrupted_meeting_work_retries_after_its_lease():
    rows = [{"subject_ids": [subject], "outcome": outcome,
             "created_at": (NOW - timedelta(minutes=minutes)).isoformat()}
            for subject, outcome, minutes in [
                ("prepared", "prepared", 1440), ("proposed", "proposed", 1440),
                ("asked", "asked", 1440), ("failed", "failed", 45),
                ("missing-closer", "no_closer", 45), ("interrupted", None, 45),
                ("running", None, 5), ("recent-failure", "failed", 5),
            ]]
    assert handled_subjects(rows, NOW) == {"prepared", "proposed", "asked", "running", "recent-failure"}


def test_draft_has_no_delivery_timestamp_or_change_of_turn(monkeypatch):
    from app.agents.sales.outreach_specialist import OutreachSpecialist
    from app.repositories import conversation_repository

    stored, touched, opened = [], [], []

    class DB:
        def table(self, name):
            return self

        def insert(self, row):
            stored.append(row)
            return self

        def execute(self):
            return SimpleNamespace(data=[{"id": "draft"}])

    class Conversations:
        def for_lead(self, *args, **kwargs):
            opened.append(kwargs)
            return {"id": "thread"}

        def touch(self, *args, **kwargs):
            touched.append(args)

    def init_messages(self):
        self._db = DB()
        self._table = "messages"
    monkeypatch.setattr(conversation_repository.MessageRepository, "__init__", init_messages)
    monkeypatch.setattr(conversation_repository, "ConversationRepository", Conversations)
    casey = OutreachSpecialist.__new__(OutreachSpecialist)
    casey.company_id = "co"
    assert casey._record_outbound({"id": "lead"}, "Hello", "Draft", sent=False)
    assert "sent_at" not in stored[0] and touched == []
    assert opened[0]["initial_status"] == "needs_human"
    assert "approval" in opened[0]["needs_human_reason"]
    text = conversation_repository.MessageRepository.as_transcript(stored)
    assert "draft; not sent" in text
