"""A director's week runs as planned: a finished step is "done" to whatever waits on it, whatever word a
model used for it; an address written as a markdown link still reaches the tool; a step that stops on an
error says it was ours to fix, in words; and the team's unpublished drafts go to the people who work from
them, not to every step. Pure and mocked: no database, no model."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.agents.base import clean_url, clean_url_args
from app.repositories import initiative_repository as ir
from app.services.company.initiative_runner import due_steps, stopped_on
from app.services.departments import mission


@pytest.mark.parametrize("said,status", [
    ("completed", "done"), ("Done", "done"), ("finished", "done"), ("in progress", "in_progress"),
    ("blocked", "blocked"), ("pending", "pending"), ("cancelled", ""), ("", ""),
])
def test_a_step_status_is_one_the_runner_reads(said, status):
    assert ir.step_status(said) == status


def test_a_step_saved_as_completed_lets_what_waits_on_it_run(monkeypatch):
    patches = []

    class Query:
        def __init__(self, patch):
            patches.append(patch)

        def eq(self, *a):
            return self

        def execute(self):
            return SimpleNamespace(data=[{"id": "s1", **patches[-1]}])

    repo = ir.InitiativeRepository.__new__(ir.InitiativeRepository)
    repo._db = SimpleNamespace(table=lambda name: SimpleNamespace(update=Query))
    assert repo.set_step_status("s1", "co", "completed")["status"] == "done"
    assert repo.set_step_status("s1", "co", "cancelled") is None and len(patches) == 1
    steps = [{"id": "s1", "owner": "Marketing", "status": "done"},
             {"id": "s2", "owner": "Marketing", "status": "pending", "depends_on": ["s1"]}]
    assert [s["id"] for s in due_steps(steps, ["Marketing"], datetime(2026, 11, 19).date())] == ["s2"]


@pytest.mark.parametrize("given,read", [
    ("[https://www.ourco.example](https://www.ourco.example)", "https://www.ourco.example"),
    ("https://www.ourco.example](https://www.ourco.example)", "https://www.ourco.example"),
    ("<https://ourco.example/pricing>.", "https://ourco.example/pricing"),
    ("[ourco.example]", "ourco.example"),
    ("https://ourco.example/[product]", "https://ourco.example/[product]"),
    ("Our Co", "Our Co"),
])
def test_an_address_written_as_a_markdown_link_reaches_the_tool_as_an_address(given, read):
    assert clean_url(given) == read


def test_only_arguments_that_hold_an_address_are_cleaned():
    args = {"page_url": "[x](https://ourco.example/a)", "urls": ["<https://ourco.example/b>"],
            "site_name": "Our Co", "notes": "[x](https://ourco.example/a)", "limit": 3}
    assert clean_url_args(args) == {"page_url": "https://ourco.example/a", "urls": ["https://ourco.example/b"],
                                    "site_name": "Our Co", "notes": "[x](https://ourco.example/a)", "limit": 3}


def test_every_tool_call_reaches_the_agent_with_its_addresses_cleaned():
    from app.agents.base import EmployeeAgent
    seen = []

    class Agent(EmployeeAgent):
        def _execute_extra(self, name, args):
            seen.append(args)
            return {"ok": True}, {"type": "ok"}

    a = Agent.__new__(Agent)
    a.node, a.company_id, a._call_cache, a._tools_used = {"role": "seo_specialist"}, "co", {}, []
    a._orch_emit = None
    a._tools = lambda: [{"function": {"name": "audit_page"}}]
    a._execute("audit_page", {"url": "[ourco.example](https://ourco.example/)"}, [])
    assert seen == [{"url": "https://ourco.example/"}]


def test_a_step_that_stops_on_an_error_says_it_is_ours_to_fix():
    why = stopped_on(ValueError("Invalid IPv6 URL"))
    assert why.startswith("It stopped on an error on our side, not on anything you need to do")
    assert "(ValueError: Invalid IPv6 URL)" in why


def test_the_teams_drafts_go_only_to_the_parts_of_people_who_work_from_them(monkeypatch):
    saved = []

    class Plans:
        def find_by_name(self, *a):
            return None

        def active(self, *a, **kw):
            return []

        def create(self, *a, **kw):
            return {"id": "plan"}

        def steps_for(self, *a):
            return {}

        def add_steps(self, initiative_id, company_id, steps):
            saved.extend(steps)
            return len(steps)

    monkeypatch.setattr(ir, "InitiativeRepository", Plans)
    week = {"mission": "Ship the week.", "work": [
        {"who": "Quinn", "role": "social_media_manager", "what": "Write three posts", "done_when": "3 drafts",
         "day": "2026-11-19"},
        {"who": "Reese", "role": "seo_specialist", "what": "Audit the product pages", "done_when": "A report",
         "day": "2026-11-19"}]}
    drafts = "WHAT IS ALREADY WRITTEN AND UNPUBLISHED:\n[1] (twitter) A draft."
    mission.open_week({"id": "co", "timezone": "UTC"}, {"name": "Marketing"}, week,
                      datetime(2026, 11, 19, tzinfo=timezone.utc), on_file=drafts,
                      on_file_for={"social_media_manager"})
    assert drafts in saved[0]["brief"] and drafts not in saved[1]["brief"]
    saved.clear()
    mission.open_week({"id": "co", "timezone": "UTC"}, {"name": "Sales"}, week,
                      datetime(2026, 11, 19, tzinfo=timezone.utc), on_file=drafts)
    assert all(drafts in s["brief"] for s in saved)          # no roles named: every part, as before
