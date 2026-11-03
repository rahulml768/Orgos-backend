"""A meeting with a lead is work for whoever on the team takes it: prepared before, followed
through after.

The call plan and the proposal are a model's and are checked live. These cover what code
decides: which meetings are due which piece of work, that each is done once, that nothing
is drafted when nothing is on file, and that a draft moves nothing in the pipeline.
"""
from datetime import datetime, timedelta, timezone

from app.services.departments import loop as loop_mod
from app.services.departments import meetings as mod
from app.services.departments.charters import SALES
from app.services.departments.meetings import (MEETING_PREP, PROPOSAL_DRAFT, MeetingWork,
                                               due_meetings, said_when)

NOW = datetime(2026, 10, 7, 12, tzinfo=timezone.utc)


def at(hours):
    return (NOW + timedelta(hours=hours)).isoformat()


def meeting(mid, hours, status="booked", **more):
    return {"id": mid, "lead_id": "L1", "status": status,
            "scheduled_for": None if hours is None else at(hours), **more}


# ── which meetings are due what ─────────────────────────────────────────────

def test_a_booked_call_is_prepared_and_a_finished_one_gets_a_proposal():
    rows = [meeting("soon", 20), meeting("later", 100), meeting("untimed", None),
            meeting("just-over", -2), meeting("still-on", -0.5), meeting("long-ago", -24 * 6),
            meeting("cancelled", 20, status="cancelled")]
    prepare, propose = due_meetings(rows, set(), set(), NOW)
    assert [m["id"] for m in prepare] == ["soon", "later", "untimed"]      # soonest first
    assert [m["id"] for m in propose] == ["just-over"]
    # half an hour in is not over; six days ago is too late to be useful


def test_each_meeting_is_done_once():
    rows = [meeting("soon", 20), meeting("just-over", -2)]
    prepare, propose = due_meetings(rows, {"soon"}, {"just-over"}, NOW)
    assert prepare == [] and propose == []


def test_a_call_already_over_is_not_prepared_for():
    prepare, _ = due_meetings([meeting("over", -3)], set(), set(), NOW)
    assert prepare == []


def test_the_time_is_said_in_the_companys_own_zone():
    m = {"scheduled_for": "2026-10-08T08:30:00+00:00"}
    assert said_when(m, "Asia/Calcutta") == "Thu 08 Oct, 14:00 (Asia/Calcutta)"
    assert said_when(m, None) == "Thu 08 Oct, 08:30 (UTC)"
    assert said_when({}, None) == "no time recorded"


# ── the work, with the team faked ───────────────────────────────────────────

LEAD = {"id": "L1", "company_name": "Orbit Dental", "target_domain": "orbit.example",
        "name": "Tom Reed", "status": "meeting", "notes": "Asked for a call about onboarding.",
        "captured_at": at(-240)}
COMPANY = {"id": "co", "name": "Agentra", "timezone": "Asia/Calcutta",
           "description": "An AI organization OS."}
DEPT = {"id": "d", "name": "Sales"}


class Morgan:
    def __init__(self):
        self.asked = {}

    def _discovery_call_plan(self, args):
        self.asked["plan"] = args
        return {"success": True, "content": "# Discovery call plan\n## Objections to expect"}, {}

    def _write_proposal(self, args):
        self.asked["proposal"] = args
        return {"success": True, "content": "# Proposal - Orbit Dental\nPrice: [TO CONFIRM]"}, {}


def wire(monkeypatch, team=None):
    morgan, told = Morgan(), []
    monkeypatch.setattr(MeetingWork, "_team", staticmethod(lambda dept: team if team is not None else {
        "account_executive": {"name": "Morgan", "role": "account_executive"}}))
    monkeypatch.setattr(MeetingWork, "_agent", staticmethod(lambda company, dept, node: morgan))
    monkeypatch.setattr(MeetingWork, "_known", lambda self, *a, **k: "Company: Orbit Dental")
    monkeypatch.setattr(MeetingWork, "_tell", staticmethod(
        lambda company, short, full, **k: told.append({"short": short, "full": full, **k})))
    return morgan, told


def test_the_closer_prepares_the_call_from_what_is_on_file(monkeypatch):
    morgan, told = wire(monkeypatch)
    m = meeting("m1", 20, notes="a call")
    assert MeetingWork(loop_mod.DepartmentLoop())._prepare(COMPANY, DEPT, SALES, m, LEAD, NOW) == "prepared"
    assert morgan.asked["plan"]["prospect"].startswith("Orbit Dental\n\nCompany: Orbit Dental")
    assert "the call booked for" in morgan.asked["plan"]["call_goal"]
    assert told[0]["kind"] == "meeting_prep" and told[0]["title"] == "Call prep - Orbit Dental"
    assert "with Tom Reed" in told[0]["short"] and "Prepared by Morgan" in told[0]["short"]
    assert "## Objections to expect" in told[0]["full"]
    assert "## What this is based on\nCompany: Orbit Dental" in told[0]["full"]


def test_a_team_with_nobody_to_take_the_call_prepares_nothing(monkeypatch):
    morgan, told = wire(monkeypatch, team={})
    work = MeetingWork(loop_mod.DepartmentLoop())
    assert work._prepare(COMPANY, DEPT, SALES, meeting("m1", 20), LEAD, NOW) == "no_closer"
    assert told == [] and morgan.asked == {}


def test_after_the_call_a_proposal_is_drafted_and_nothing_in_the_pipeline_moves(monkeypatch):
    morgan, told = wire(monkeypatch)
    monkeypatch.setattr(MeetingWork, "_proposal_brief", staticmethod(lambda company, who, name, known: {
        "problem": "Onboarding takes them a week per hire.",
        "solution_outline": "AI employees that run onboarding.",
        "to_confirm": ["the price agreed", "start date"]}))
    out = MeetingWork(loop_mod.DepartmentLoop())._propose(
        COMPANY, DEPT, SALES, meeting("m1", -2), LEAD, NOW)
    assert out == "proposed"
    sent = morgan.asked["proposal"]
    # no lead_id: a draft opens no deal and moves no stage
    assert "lead_id" not in sent and sent["client"] == "Orbit Dental"
    assert "[TO CONFIRM]" in sent["pricing_hint"]
    assert told[0]["kind"] == "meeting_followup"
    assert "- the price agreed\n- start date" in told[0]["short"]
    assert "Nobody on the team was in the call" in told[0]["short"]


def test_with_nothing_on_file_about_what_they_need_no_proposal_is_invented(monkeypatch):
    morgan, told = wire(monkeypatch)
    monkeypatch.setattr(MeetingWork, "_proposal_brief", staticmethod(
        lambda company, who, name, known: {"problem": "", "solution_outline": "", "to_confirm": []}))
    out = MeetingWork(loop_mod.DepartmentLoop())._propose(
        COMPANY, DEPT, SALES, meeting("m1", -2), LEAD, NOW)
    assert out == "asked" and "proposal" not in morgan.asked
    assert "one written now would be made up" in told[0]["short"]


def test_the_work_is_recorded_before_it_runs_and_once_per_tick(monkeypatch):
    from app.repositories import department_signal_repository

    class Store:
        recorded, outcomes = [], []

        def subjects(self, cid, dept, kind, **kwargs):
            return set()

        def record(self, row):
            self.recorded.append(row)
            return {**row, "id": f"sig-{len(self.recorded)}"}

        def set_outcome(self, sid, cid, outcome, note=""):
            self.outcomes.append((sid, outcome))

    store = Store()
    monkeypatch.setattr(department_signal_repository, "DepartmentSignalRepository", lambda: store)
    rows = [meeting("soon", 20), meeting("later", 100), meeting("just-over", -2)]

    class Query:
        def __getattr__(self, name):
            return lambda *a, **k: self

        def execute(self):
            return type("R", (), {"data": rows})()

    import app.db.client as client
    monkeypatch.setattr(client, "supabase", type("S", (), {"table": lambda self, t: Query()})())
    monkeypatch.setattr(MeetingWork, "_lead", staticmethod(lambda cid, lid: LEAD))
    seen = []
    monkeypatch.setattr(MeetingWork, "_prepare", lambda self, c, d, ch, m, lead, now: (
        seen.append(("prep", m["id"], len(store.recorded))) or "prepared"))
    monkeypatch.setattr(MeetingWork, "_propose", lambda self, c, d, ch, m, lead, now: (
        seen.append(("proposal", m["id"], len(store.recorded))) or "proposed"))
    out = MeetingWork(loop_mod.DepartmentLoop()).run(COMPANY, DEPT, SALES, NOW)
    assert out == {"prepared": 1, "proposed": 1}
    # the soonest call only, and its row was already written when the work began
    assert seen == [("prep", "soon", 1), ("proposal", "just-over", 2)]
    assert [r["kind"] for r in store.recorded] == [MEETING_PREP, PROPOSAL_DRAFT]
    assert store.recorded[0]["subject_ids"] == ["soon"] and store.recorded[0]["acted_on"] == ["L1"]
    assert store.outcomes == [("sig-1", "prepared"), ("sig-2", "proposed")]


def test_call_prep_and_proposal_drafts_are_not_measured_as_emails(monkeypatch):
    rows = [{"id": "s1", "kind": MEETING_PREP, "acted_on": ["L1"]},
            {"id": "s2", "kind": PROPOSAL_DRAFT, "acted_on": ["L1"]}]
    assert loop_mod.measure("co", rows) == []


def test_failed_meeting_work_is_retried_and_success_is_not(monkeypatch):
    from app.repositories import department_signal_repository
    from app.repositories.department_signal_repository import handled_subjects
    import app.db.client as client

    class Store:
        def __init__(self):
            self.rows = []

        def subjects(self, cid, dept, kind, *, now):
            return handled_subjects([r for r in self.rows if r["kind"] == kind], now)

        def record(self, row):
            saved = {**row, "id": str(len(self.rows)), "created_at": clock[0].isoformat()}
            self.rows.append(saved)
            return saved

        def set_outcome(self, sid, cid, outcome):
            self.rows[int(sid)]["outcome"] = outcome

    class Query:
        def __getattr__(self, name):
            return lambda *a, **k: self

        def execute(self):
            return type("R", (), {"data": [meeting("soon", 20)]})()

    clock, calls = [NOW], []
    store = Store()
    monkeypatch.setattr(department_signal_repository, "DepartmentSignalRepository", lambda: store)
    monkeypatch.setattr(client, "supabase", type("S", (), {"table": lambda self, t: Query()})())
    monkeypatch.setattr(MeetingWork, "_lead", staticmethod(lambda *args: LEAD))

    def prepare(*args):
        calls.append(1)
        return "failed" if len(calls) == 1 else "prepared"

    monkeypatch.setattr(MeetingWork, "_prepare", prepare)
    work = MeetingWork(loop_mod.DepartmentLoop())
    assert work.run(COMPANY, DEPT, SALES, clock[0]) == {"failed": 1}
    assert work.run(COMPANY, DEPT, SALES, clock[0]) == {}
    clock[0] += timedelta(minutes=31)
    assert work.run(COMPANY, DEPT, SALES, clock[0]) == {"prepared": 1}
    clock[0] += timedelta(minutes=31)
    assert work.run(COMPANY, DEPT, SALES, clock[0]) == {}
    assert len(calls) == 2


def test_meeting_work_never_runs_without_a_durable_record(monkeypatch):
    from app.repositories import department_signal_repository
    import app.db.client as client

    class Store:
        def subjects(self, *args, **kwargs):
            return set()

        def record(self, row):
            return None

    class Query:
        def __getattr__(self, name):
            return lambda *a, **k: self

        def execute(self):
            return type("R", (), {"data": [meeting("soon", 20)]})()

    monkeypatch.setattr(department_signal_repository, "DepartmentSignalRepository", Store)
    monkeypatch.setattr(client, "supabase", type("S", (), {"table": lambda self, t: Query()})())
    monkeypatch.setattr(MeetingWork, "_lead", staticmethod(lambda *args: LEAD))
    called = []
    monkeypatch.setattr(MeetingWork, "_prepare", lambda *args: called.append(1))
    assert MeetingWork(loop_mod.DepartmentLoop()).run(COMPANY, DEPT, SALES, NOW) == {"not_recorded": 1}
    assert called == []


# ── one tool call returns its own piece ──────────────────────────────────────

def test_a_tools_result_is_the_piece_it_made_not_everything_made_so_far():
    from app.agents.marketing.content_base import ContentBaseAgent

    agent = ContentBaseAgent.__new__(ContentBaseAgent)
    first = agent._add_deliverable("# Account research - Marblism\n\nSells AI employees.")
    second = agent._add_deliverable("# Account research - MAI Agents\n\nPerformance marketing.")
    assert first.startswith("# Account research - Marblism")
    assert second == "# Account research - MAI Agents\n\nPerformance marketing."
    # what the run shows at the end still has both
    assert "Marblism" in agent._primary_deliverable and "MAI Agents" in agent._primary_deliverable
