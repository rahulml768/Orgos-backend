"""The dashboard's week: counted from rows, and a goal that can only aim at what is counted."""

import json

from app.services.analytics import week_service as ws


class _Memory:
    def __init__(self, rows=None):
        self.rows, self.saved = rows or [], []

    def get_by_type(self, company_id, memory_type, limit=20):
        return self.rows

    def save(self, **kw):
        self.saved.append(kw)


def _setup(monkeypatch, tables, memory, goal=None):
    asked = []

    def rows(table, cols, company_id, *, status=None, since_col=None, since=None, order=None, limit=100):
        return [r for r in tables.get(table, []) if status is None or r.get("status") == status]

    def ask(prompt, tokens=0):
        asked.append(prompt)
        return goal or {}

    monkeypatch.setattr(ws.WeekService, "_rows", staticmethod(rows))
    monkeypatch.setattr(ws, "live_now", lambda company_id, depts: [])
    monkeypatch.setattr(ws, "worked_this_week", lambda company_id, since, depts: [])
    monkeypatch.setattr(ws.WeekService, "_company", staticmethod(lambda cid: {"name": "Acme"}))
    monkeypatch.setattr("app.repositories.memory_repository.MemoryRepository", lambda: memory)
    monkeypatch.setattr("app.services.departments.marketing_setup.ask_json", ask)
    return asked


TABLES = {
    "tasks": [
        {"title": "Blog post on invoicing", "assigned_to": "content_writer", "status": "done",
         "department_id": "mkt", "updated_at": "2026-11-03T10:00:00Z", "departments": {"name": "Marketing"}},
        {"title": "Email 20 plumbers", "assigned_to": "outreach_specialist", "status": "done",
         "department_id": "sales", "updated_at": "2026-11-04T10:00:00Z", "departments": {"name": "Sales"}},
        {"title": "Fix the homepage description", "assigned_to": "seo_specialist", "status": "in_progress",
         "department_id": "mkt", "updated_at": "2026-11-04T09:00:00Z", "departments": {"name": "Marketing"}},
    ],
    "approvals": [
        {"title": "LinkedIn post", "status": "approved", "department_id": "mkt",
         "reviewed_at": "2026-11-04T12:00:00Z", "departments": {"name": "Marketing"}},
        {"title": "Launch email", "status": "pending", "department_id": "sales"},
    ],
    "leads": [{"id": 1}, {"id": 2}, {"id": 3}],
}


def test_the_week_is_counted_from_rows_and_traffic_is_not_connected_rather_than_zero(monkeypatch):
    goal = {"headline": "Get Acme in front of plumbers", "targets": [
        {"metric": "tasks_done", "target": 4, "label": "work finished"},
        {"metric": "leads_new", "target": 6, "label": "new leads"}]}
    _setup(monkeypatch, TABLES, _Memory(), goal)
    week = ws.WeekService().get_week("c1")
    assert week["results"] == {"tasks_done": 2, "approved": 1, "leads_new": 3, "traffic": None}
    assert week["waiting"] == 1
    assert [d["title"] for d in week["done"]] == ["LinkedIn post", "Email 20 plumbers", "Blog post on invoicing"]
    # An in_progress task is work handed back and not yet closed - nobody is running it.
    assert week["working"] == [] and week["worked"] == []
    targets = {t["metric"]: t for t in week["goal"]["targets"]}
    assert targets["tasks_done"]["current"] == 2 and targets["tasks_done"]["pct"] == 50
    assert targets["leads_new"]["pct"] == 50


def test_a_goal_can_only_aim_at_counted_metrics_with_sane_numbers():
    raw = {"headline": "Grow", "targets": [
        {"metric": "revenue", "target": 10000, "label": "money"},
        {"metric": "tasks_done", "target": 500},
        {"metric": "approved", "target": "3"},
        {"metric": "approved", "target": 5}]}
    assert ws._clean_goal(raw) == {"headline": "Grow", "targets": [
        {"metric": "approved", "target": 3, "label": "items you approved"}]}
    assert ws._clean_goal({"headline": "", "targets": raw["targets"]}) is None


def test_this_weeks_goal_is_written_once_and_reused(monkeypatch):
    key = ws.week_key(ws.week_start())
    saved = {"headline": "Ship the launch", "targets": [{"metric": "approved", "target": 3, "label": "approved"}]}
    memory = _Memory([{"content": f"Weekly goal {key}: " + json.dumps(saved)}])
    asked = _setup(monkeypatch, TABLES, memory)
    week = ws.WeekService().get_week("c1")
    assert week["goal"]["headline"] == "Ship the launch" and not asked and not memory.saved

    memory = _Memory([{"content": "Weekly goal 2020-W01: " + json.dumps(saved)}])
    asked = _setup(monkeypatch, TABLES, memory, {"headline": "New week", "targets": [
        {"metric": "tasks_done", "target": 5, "label": "done"}]})
    week = ws.WeekService().get_week("c1")
    assert week["goal"]["headline"] == "New week" and len(asked) == 1
    assert memory.saved[0]["title"] == f"Weekly goal {key}"


def test_someone_who_sees_one_department_gets_its_work_and_no_company_lead_count(monkeypatch):
    asked = _setup(monkeypatch, TABLES, _Memory())
    week = ws.WeekService().get_week("c1", rbac={"is_full_access": False, "department_ids": ["mkt"]})
    assert week["results"]["tasks_done"] == 1 and week["results"]["leads_new"] is None
    assert week["waiting"] == 0
    assert all(d["team"] == "Marketing" for d in week["done"])
    # Only someone who runs the whole company has a goal written for it.
    assert week["goal"] is None and not asked
