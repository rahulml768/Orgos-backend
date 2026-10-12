"""First-plan delivery stays single, scoped and recoverable after interruptions."""
import copy
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.services.company import growth_plan_service as growth


@pytest.fixture
def env(monkeypatch):
    class Messages:
        def __init__(self):
            self.rows = []
        def get_by_session(self, session):
            return copy.deepcopy([row for row in self.rows if row["session_id"] == session])
        def add(self, session, role, content, metadata=None):
            row = {"id": str(len(self.rows) + 1), "session_id": session,
                   "role": role, "content": content, "metadata": metadata or {}}
            self.rows.append(row)
            return copy.deepcopy(row)
        def compare_and_set_metadata(self, message, session, expected, patch):
            row = next((r for r in self.rows if r["id"] == message and r["session_id"] == session), None)
            if not row or row["metadata"] != expected:
                return None
            row["metadata"] = {**expected, **patch}
            return copy.deepcopy(row)
    class Sessions:
        def __init__(self):
            self.rows = {}
        def find_by_external_ref(self, company, ref):
            return self.rows.get(company)
        def create_session(self, company, **kwargs):
            row = {"id": "thread-" + company, "company_id": company, **kwargs}
            self.rows[company] = row
            return row
        def get_session(self, session, company):
            row = self.rows.get(company)
            return row if row and row["id"] == session else None
        def touch(self, session):
            pass
    messages, sessions, threads = Messages(), Sessions(), []
    class Thread:
        def __init__(self, target, args, **kwargs):
            self.target, self.args = target, args
        def start(self):
            threads.append(self)
        def run(self):
            return self.target(*self.args)
    growth._WRITERS.clear()
    monkeypatch.setattr(growth, "_messages", lambda: messages)
    monkeypatch.setattr(growth, "_sessions", lambda: sessions)
    monkeypatch.setattr(growth.threading, "Thread", Thread)
    monkeypatch.setattr(growth, "_research_ready", lambda company: True)
    evidence = {"company": {"name": "Fresh company"}, "connected": [],
                "team": [{"name": "Blake", "role": "Content Writer", "department": "Marketing"}]}
    monkeypatch.setattr(growth, "gather", lambda company: evidence)
    monkeypatch.setattr(growth, "_plan", lambda data: {"weeks": [{"week": 1,
        "theme": "Learn", "tasks": [{"task": "Draft an introduction", "owner": "Blake",
                                      "owner_role": "Content Writer"}]}]})
    yield SimpleNamespace(messages=messages, sessions=sessions, threads=threads)
    growth._WRITERS.clear()


def test_repeat_completion_writes_exactly_one_plan(env):
    session = growth.start("company-a")
    assert growth.start("company-a") == session
    assert len(env.threads) == 1 and len(env.sessions.rows) == 1
    env.threads[0].run()
    rows = env.messages.get_by_session(session)
    assert sum(bool(r["metadata"].get("growth_plan")) for r in rows) == 1
    assert rows[0]["metadata"]["growth_plan_status"] == "ready"
    assert growth.start("company-a") == session and len(env.threads) == 1


def test_recovery_waits_for_live_persisted_writer(env):
    session = growth.start("company-a")
    growth._WRITERS.clear()  # Another API process has no local reservation.
    growth.recover_pending("company-a", session, env.messages.get_by_session(session))
    assert len(env.threads) == 1


def test_expired_writer_recovery_has_one_retry_budget(env):
    session = growth.start("company-a")
    growth._WRITERS.clear()
    env.messages.rows[0]["metadata"]["growth_plan_writer_expires_at"] = (
        growth._now() - timedelta(seconds=1)).isoformat()
    growth.recover_pending("company-a", session, env.messages.get_by_session(session))
    assert len(env.threads) == 2 and env.messages.rows[0]["metadata"]["growth_plan_attempts"] == 2
    growth._WRITERS.clear()
    env.messages.rows[0]["metadata"]["growth_plan_writer_expires_at"] = (
        growth._now() - timedelta(seconds=1)).isoformat()
    for _ in range(3):
        growth.recover_pending("company-a", session, env.messages.get_by_session(session))
    assert len(env.threads) == 2
    assert sum(bool(row["metadata"].get("growth_plan_failed")) for row in env.messages.rows) == 1


def test_foreign_or_other_chat_cannot_trigger_recovery(env):
    session = growth.start("company-a")
    rows = env.messages.get_by_session(session)
    growth._WRITERS.clear()
    growth.recover_pending("company-b", session, rows)
    env.sessions.rows["company-a"]["external_ref"] = "initiative:other"
    growth.recover_pending("company-a", session, rows)
    assert len(env.threads) == 1 and "company-b" not in env.sessions.rows


def test_failure_releases_claim_and_retry_can_finish(env, monkeypatch):
    session = growth.start("company-a")
    original = growth._plan
    monkeypatch.setattr(growth, "_plan", lambda _: (_ for _ in ()).throw(RuntimeError("temporary model failure")))
    env.threads[0].run()
    assert "company-a" not in growth._WRITERS
    assert env.messages.rows[0]["metadata"]["growth_plan_writer_id"] is None
    monkeypatch.setattr(growth, "_plan", original)
    growth.recover_pending("company-a", session, env.messages.get_by_session(session))
    env.threads[1].run()
    assert sum(bool(row["metadata"].get("growth_plan")) for row in env.messages.rows) == 1


def test_former_writer_cannot_publish_after_reclaim(env, monkeypatch):
    session = growth.start("company-a")
    def delayed_result(evidence):
        env.messages.rows[0]["metadata"]["growth_plan_writer_id"] = "new-process"
        return {"weeks": [{"week": 1, "tasks": [{"task": "Write", "owner": "Blake"}]}]}
    monkeypatch.setattr(growth, "_plan", delayed_result)
    env.threads[0].run()
    assert not any(row["metadata"].get("growth_plan") for row in env.messages.rows)


def test_read_route_checks_permissions_before_recovery(monkeypatch):
    from app.api.v1 import chat_controller as controller
    order = []
    monkeypatch.setattr(controller, "_guard_thread", lambda *args: order.append("guard"))
    monkeypatch.setattr(controller.container.chat, "get_session_messages", lambda *args: [])
    monkeypatch.setattr(growth, "recover_pending", lambda *args: order.append("recover"))
    controller.get_messages("thread-a", auth={"session": {"active_company_id": "company-a"}}, rbac={})
    assert order == ["guard", "recover"]
