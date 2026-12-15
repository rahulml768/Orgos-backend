"""The connector reads what the app shows - briefings, plans and team activity, the posts
calendar, AI visibility, connections, routines - under the rule the rest of it keeps:
the owner and admins see the workspace, anyone else their own departments' part of it."""
import pytest

from app.mcp import workspace

OWNER = workspace.Principal(user_id="u-owner", company_id="c1", rbac={"role": "owner", "is_full_access": True})
MEMBER = workspace.Principal(user_id="u-sales", company_id="c1",
                             rbac={"role": "member", "is_full_access": False, "department_ids": ["d-sales"]})
NAMES = {"d-sales": "Sales", "d-marketing": "Marketing"}


@pytest.fixture(autouse=True)
def _departments(monkeypatch):
    monkeypatch.setattr(workspace, "_department_names", lambda c: dict(NAMES))


def test_briefings_are_the_owners_and_a_member_reads_only_what_was_sent_to_them(monkeypatch):
    from app.repositories.briefing_repository import BriefingRepository
    rows = [{"kind": "daily", "user_id": "u-owner", "content": "x" * 7000, "sent_at": "2026-12-14T03:55:00+00:00"},
            {"kind": "weekly", "user_id": "u-owner", "content": "Weekly review", "sent_at": "2026-12-11T03:48:00+00:00"},
            {"kind": None, "user_id": "u-sales", "content": "Your morning", "sent_at": "2026-12-10T03:48:00+00:00"}]
    monkeypatch.setattr(BriefingRepository, "list_recent", lambda self, c, limit=30: rows)
    every = workspace.briefings(OWNER)
    assert [b["kind"] for b in every] == ["daily", "weekly", "daily"]
    assert every[0]["truncated"] and len(every[0]["content"]) == workspace.BRIEFING_CHARS
    assert [b["content"] for b in workspace.briefings(OWNER, "weekly")] == ["Weekly review"]
    assert [b["content"] for b in workspace.briefings(MEMBER)] == ["Your morning"]


def test_team_activity_is_one_of_the_members_own_departments(monkeypatch):
    from app.services.company import team_activity as ta
    asked = []

    def record(company_id, days=7, department=None):
        asked.append(department)
        return {"as_of": "today 09:00", "missions": [], "departments": {},
                "waiting_on_founder": {"approvals_pending": 5}, "today": ["..."]}

    monkeypatch.setattr(ta, "team_activity", record)
    whole = workspace.team(OWNER)
    assert asked[-1] is None and "waiting_on_founder" in whole
    mine = workspace.team(MEMBER)
    assert asked[-1] == "Sales" and "waiting_on_founder" not in mine and "today" not in mine
    assert workspace.team(MEMBER, "sales")["missions"] == [] and asked[-1] == "Sales"
    with pytest.raises(workspace.NotAllowed, match="Yours: Sales"):
        workspace.team(MEMBER, "Marketing")


def test_posts_follow_departments_and_undated_drafts_come_last(monkeypatch):
    from app.core.container import container
    rows = [{"id": "p1", "department_id": None, "scheduled_at": "2026-12-16T09:00:00+00:00", "body": "company-wide"},
            {"id": "p2", "department_id": "d-sales", "scheduled_at": None, "body": "y" * 2000},
            {"id": "p3", "department_id": "d-sales", "scheduled_at": "2026-12-15T09:00:00+00:00", "body": "soon"}]
    monkeypatch.setattr(type(container.calendar), "list_range",
                        lambda self, c, start, end, status=None, **k: list(rows), raising=False)
    assert [r["id"] for r in workspace.posts(OWNER)] == ["p3", "p1", "p2"]
    member = workspace.posts(MEMBER)
    assert [r["id"] for r in member] == ["p3", "p2"] and len(member[1]["text"]) == workspace.POST_CHARS


def test_company_wide_views_are_the_owners_and_never_carry_credentials(monkeypatch):
    from app.core.container import container
    monkeypatch.setattr(type(container.integration), "get_company_integrations",
                        lambda self, c: [{"provider": "gmail", "status": "connected", "config": {"email": "x"},
                                          "created_at": "2026-11-29T00:00:00+00:00"}], raising=False)
    with pytest.raises(workspace.NotAllowed):
        workspace.connections(MEMBER)
    with pytest.raises(workspace.NotAllowed):
        workspace.ai_visibility(MEMBER)
    listed = workspace.connections(OWNER)
    assert listed == [{"provider": "gmail", "status": "connected", "since": "2026-11-29T00:00:00+00:00",
                       "manage_in_app": workspace.app_url("/integrations")}]


def test_ai_visibility_reads_the_scan_without_its_raw_insights(monkeypatch):
    from app.services.ai_visibility.service import VisibilityService
    monkeypatch.setattr(VisibilityService, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(VisibilityService, "status", lambda self, c: {
        "tracking": {"questions": ["q1"]}, "engines": {"connected": ["A"], "not_connected": []},
        "history": [{"week_start": "2026-12-14", "score": 0.0}],
        "latest": {"week_start": "2026-12-14", "score": 0.0, "insights": {"big": "x"}, "fixes": ["Add llms.txt"]},
        "change": {"comparable": False}, "scan": None})
    out = workspace.ai_visibility(OWNER)
    assert out["questions"] == ["q1"] and out["latest"]["fixes"] == ["Add llms.txt"]
    assert "insights" not in out["latest"] and out["scan_running"] is False


def test_routines_follow_the_members_teams(monkeypatch):
    from app.services.routines.service import RoutineService
    monkeypatch.setattr(RoutineService, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(RoutineService, "list", lambda self, c: [
        {"id": "r1", "team": "Sales"}, {"id": "r2", "team": "Marketing"}, {"id": "r3", "team": None}])
    assert [r["id"] for r in workspace.routines(OWNER)] == ["r1", "r2", "r3"]
    assert [r["id"] for r in workspace.routines(MEMBER)] == ["r1"]
