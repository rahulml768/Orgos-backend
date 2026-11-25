"""The team cards: "Working on" only while someone is actually running; otherwise what they handed back.

Measured: every card said "Working on: ..." for days, because a task's in_progress means
"handed back, not closed yet" - Alex's delegations write it only after the specialist finished.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.analytics import week_service as ws

NOW = datetime(2026, 11, 26, 4, 30, tzinfo=timezone.utc)


def _iso(minutes_ago: float) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).isoformat()


class _Q:
    def __init__(self, rows):
        self.rows = list(rows)

    def select(self, *_a, **_k):
        return self

    def eq(self, col, val):
        self.rows = [r for r in self.rows if r.get(col) == val]
        return self

    def in_(self, col, vals):
        self.rows = [r for r in self.rows if r.get(col) in set(vals)]
        return self

    def gte(self, col, val):
        self.rows = [r for r in self.rows if str(r.get(col) or "") >= val]
        return self

    def order(self, col, desc=False):
        self.rows.sort(key=lambda r: str(r.get(col) or ""), reverse=desc)
        return self

    def limit(self, n):
        self.rows = self.rows[:n]
        return self

    def execute(self):
        return type("R", (), {"data": self.rows})()


class _DB:
    def __init__(self, tables):
        self.tables = tables

    def table(self, name):
        return _Q(self.tables.get(name, []))


TABLES = {
    "departments": [{"id": "mkt", "name": "Marketing", "company_id": "c1"},
                    {"id": "sales", "name": "Sales", "company_id": "c1"}],
    "department_employees": [
        {"name": "Reese", "department_id": "mkt", "is_active": True},
        {"name": "Noa", "department_id": "mkt", "is_active": True},
        {"name": "Sam", "department_id": "sales", "is_active": True},
    ],
    "agent_runs": [
        # Alex hands Reese a brief, Reese is mid-run right now.
        {"company_id": "c1", "created_at": _iso(4), "run_id": "r1", "agent_name": "Alex",
         "agent_role": "ceo", "tool": "delegate_to", "target_role": "seo_specialist",
         "detail": "[Marketing] Audit the pricing page"},
        {"company_id": "c1", "created_at": _iso(1), "run_id": "r1", "agent_name": "Reese",
         "agent_role": "seo_specialist", "tool": "web_search"},
        # Noa finished twenty minutes ago - not working, whatever her task row says.
        {"company_id": "c1", "created_at": _iso(20), "run_id": "r2", "agent_name": "Noa",
         "agent_role": "marketing_analyst", "tool": "recall"},
        # Sam is running, but in Sales.
        {"company_id": "c1", "created_at": _iso(2), "run_id": "r3", "agent_name": "Sam",
         "agent_role": "sdr", "tool": "recall"},
    ],
    "tasks": [
        {"company_id": "c1", "title": "[Marketing] Create a keyword map", "assigned_to": "Reese",
         "department_id": "mkt", "created_at": "2026-11-25T10:00:00+00:00", "departments": {"name": "Marketing"}},
        {"company_id": "c1", "title": "[Marketing] SEO audit", "assigned_to": "Reese",
         "department_id": "mkt", "created_at": "2026-11-24T10:00:00+00:00", "departments": {"name": "Marketing"}},
        {"company_id": "c1", "title": "[Marketing] Tracking plan", "assigned_to": "Noa",
         "department_id": "mkt", "created_at": "2026-11-24T18:35:00+00:00", "departments": {"name": "Marketing"}},
        {"company_id": "c1", "title": "[Sales] Pipeline report", "assigned_to": "Sam",
         "department_id": "sales", "created_at": "2026-11-25T09:00:00+00:00", "departments": {"name": "Sales"}},
        {"company_id": "c1", "title": "Last week's post", "assigned_to": "Noa",
         "department_id": "mkt", "created_at": "2026-11-20T09:00:00+00:00", "departments": {"name": "Marketing"}},
    ],
}


def test_only_someone_running_a_tool_in_the_last_minutes_is_working(monkeypatch):
    monkeypatch.setattr(ws, "supabase", _DB(TABLES))
    live = {r["who"]: r for r in ws.live_now("c1", None, now=NOW)}
    assert set(live) == {"Reese", "Sam"}                       # Noa stopped 20 minutes ago
    assert live["Reese"]["title"] == "[Marketing] Audit the pricing page"
    assert live["Reese"]["team"] == "Marketing"
    assert live["Sam"]["title"] == "" and live["Sam"]["doing"] == "checking memory"


def test_a_viewer_of_one_team_sees_only_that_teams_live_work(monkeypatch):
    monkeypatch.setattr(ws, "supabase", _DB(TABLES))
    assert [r["who"] for r in ws.live_now("c1", {"mkt"}, now=NOW)] == ["Reese"]


def test_nobody_is_working_when_the_log_has_gone_quiet(monkeypatch):
    quiet = {**TABLES, "agent_runs": [{**r, "created_at": _iso(30)} for r in TABLES["agent_runs"]]}
    monkeypatch.setattr(ws, "supabase", _DB(quiet))
    assert ws.live_now("c1", None, now=NOW) == []


def test_the_week_counts_what_each_person_handed_back_and_names_the_latest(monkeypatch):
    monkeypatch.setattr(ws, "supabase", _DB(TABLES))
    worked = {r["who"]: r for r in ws.worked_this_week("c1", "2026-11-23T00:00:00+00:00", None)}
    assert worked["Reese"]["count"] == 2 and worked["Reese"]["last"] == "[Marketing] Create a keyword map"
    assert worked["Noa"]["count"] == 1                          # last week's post is not this week
    mkt_only = ws.worked_this_week("c1", "2026-11-23T00:00:00+00:00", {"mkt"})
    assert {r["who"] for r in mkt_only} == {"Reese", "Noa"}
