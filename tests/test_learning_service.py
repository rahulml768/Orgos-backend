"""Tests for the auto-learning loop."""

from app.services.memory.learning_service import LearningService


class _FakeMemory:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.saved = []

    def get_durable_learnings(self, company_id, department_id=None, limit=12):
        return self.rows

    def search(self, company_id, query, limit=5):
        return []

    def save(self, *args, **kwargs):
        record = {}
        if len(args) >= 1:
            record["company_id"] = args[0]
        if len(args) >= 2:
            record["memory_type"] = args[1]
        if len(args) >= 3:
            record["title"] = args[2]
        record.update(kwargs)
        self.saved.append(record)
        return {"id": "m1"}


class _FakePrefs:
    def __init__(self, rows=None):
        self.rows = rows or []

    def get_active(self, company_id, limit=30):
        return self.rows

    def add(self, company_id, content, kind="preference", user_id=None, source=None):
        return {"id": "p1", "content": content, "kind": kind}


def test_format_block_includes_preferences_and_durable():
    svc = LearningService()
    svc._preferences = _FakePrefs([
        {"kind": "learning", "content": "Never use casual tone for LinkedIn"},
    ])
    svc._memory = _FakeMemory([
        {"memory_type": "workflow_outcome", "content": "Carousel posts outperformed single images"},
    ])
    block = svc.get_planner_context("co-1", "dept-1")
    assert "Never use casual tone" in block
    assert "Carousel posts" in block


def test_capture_rejection_saves_both_stores():
    svc = LearningService()
    svc._preferences = _FakePrefs()
    svc._memory = _FakeMemory()
    svc.capture_approval_rejection(
        "co-1",
        {"title": "Publish to Meta", "type": "workflow_gate"},
        "Headline is too salesy",
        department_id="dept-1",
    )
    assert svc._memory.saved
    assert svc._memory.saved[0]["permanent"] is True
    assert svc._memory.saved[0]["memory_type"] == "workflow_learning"


def test_summarize_outcome_fallback_without_llm(monkeypatch):
    svc = LearningService()

    def _boom(*a, **k):
        raise RuntimeError("no llm")

    monkeypatch.setattr("app.services.memory.learning_service.get_groq", _boom)
    text = svc._summarize_outcome(
        {"inputs": {"goal": "Grow on Instagram"}},
        {"name": "Social launch"},
        {"steps": {"s1": {"status": "done", "role": "content", "summary": "Posted reel script"}}},
    )
    assert text
    assert "Social launch" in text
