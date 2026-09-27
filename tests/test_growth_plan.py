"""The growth plan's hard rules: owners are real people in the right role, nothing is
suggested that is already connected, and the plan reads cleanly."""
from app.services.company.growth_plan_service import _clean, render

TEAM = [
    {"name": "Jordan", "role": "Creative Designer", "department": "Marketing"},
    {"name": "Jordan", "role": "Sales Development Rep", "department": "Sales"},
    {"name": "Blake", "role": "Content Writer", "department": "Marketing"},
]
EVIDENCE = {"team": TEAM, "connected": ["gmail"]}


def _plan(tasks, connect=()):
    return {"headline": "h", "weeks": [{"week": 1, "theme": "t", "tasks": tasks}],
            "connect": list(connect)}


def test_shared_first_name_resolves_by_role():
    out = _clean(_plan([{"task": "Find 50 leads", "owner": "Jordan",
                         "owner_role": "Sales Development Rep"}]), EVIDENCE)
    t = out["weeks"][0]["tasks"][0]
    assert t["department"] == "Sales" and t["role"] == "Sales Development Rep"


def test_ambiguous_owner_is_never_guessed():
    out = _clean(_plan([{"task": "Do a thing", "owner": "Jordan", "owner_role": ""}]), EVIDENCE)
    assert out["weeks"] == [] and "Do a thing" in out["gaps"]


def test_owner_not_on_team_goes_to_gaps():
    out = _clean(_plan([{"task": "Shoot a video", "owner": "Nobody"},
                        {"task": "Write a post", "owner": "Blake"}]), EVIDENCE)
    assert [t["task"] for t in out["weeks"][0]["tasks"]] == ["Write a post"]
    assert "Shoot a video" in out["gaps"]


def test_connect_skips_connected_and_unknown_tools():
    out = _clean(_plan([{"task": "x", "owner": "Blake"}],
                       [{"provider": "gmail", "why": "a"}, {"provider": "linkedin", "why": "b"},
                        {"provider": "myspace", "why": "c"}]), EVIDENCE)
    assert [c["provider"] for c in out["connect"]] == ["linkedin"]


def test_render_is_tight_and_friendly():
    plan = _clean(_plan([{"task": "Write\na post", "owner": "Blake",
                          "why": "Line one\nline two", "needs_approval": True}]), EVIDENCE)
    plan["where_you_stand"] = [{"point": "No blog yet", "from": "site_facts"}]
    text = render(plan, "Acme")
    assert "(your site)" in text and "site_facts" not in text
    assert "**Write a post** — Blake, Content Writer · ✋ **waits for your OK**\n  _Line one line two_" in text
