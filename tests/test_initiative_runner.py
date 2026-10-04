"""A plan's steps run themselves on their day - what code decides about that.

Which steps are due, who they belong to, what a team may do while nobody is watching, and
what the founder is told afterwards. The run itself is a real department at work and is
checked live.
"""
from datetime import date, datetime, timedelta, timezone

from app.agents.base import EmployeeAgent
from app.agents.ceo.turn_steering import dated_outcome_brief, dated_outcome_reply, plan_card
from app.agents.intent_router import RouteDecision
from app.services.company.initiative_runner import (
    _json_object, due_steps, message, owning_team,
)

TODAY = date(2026, 10, 6)
TEAMS = ["Marketing", "Sales"]


def step(sid, owner, due=None, status="pending", after=(), position=0, **more):
    return {"id": sid, "title": f"step {sid}", "owner": owner, "due_date": due,
            "status": status, "depends_on": list(after), "position": position,
            "initiative_id": "init-1", "initiative_name": "Product Launch", **more}


# ── which steps are due ─────────────────────────────────────────────────────

def test_a_teams_step_is_due_on_its_day_and_not_before():
    steps = [step("a", "Marketing", "2026-10-06"), step("b", "Marketing", "2026-10-07")]
    assert [s["id"] for s in due_steps(steps, TEAMS, TODAY)] == ["a"]


def test_an_overdue_step_still_runs_and_an_undated_one_runs_now():
    steps = [step("late", "Sales", "2026-10-03"), step("undated", "Marketing")]
    assert {s["id"] for s in due_steps(steps, TEAMS, TODAY)} == {"late", "undated"}


def test_the_founders_steps_and_ownerless_steps_are_never_run():
    steps = [step("a", "founder", "2026-10-06"), step("b", None, "2026-10-06"),
             step("c", "Legal", "2026-10-06")]          # Legal is not installed
    assert due_steps(steps, TEAMS, TODAY) == []


def test_a_step_waits_for_what_it_depends_on():
    steps = [step("page", "Marketing", "2026-10-05", status="in_progress",
                  updated_at=datetime.now(timezone.utc).isoformat()),
             step("post", "Marketing", "2026-10-06", after=["page"])]
    assert due_steps(steps, TEAMS, TODAY) == []
    steps[0]["status"] = "done"
    assert [s["id"] for s in due_steps(steps, TEAMS, TODAY)] == ["post"]


def test_a_dependency_on_a_closed_initiative_does_not_hold_a_step_for_ever():
    assert [s["id"] for s in due_steps(
        [step("post", "Marketing", "2026-10-06", after=["gone"])], TEAMS, TODAY)] == ["post"]


def test_done_and_blocked_steps_are_left_alone():
    steps = [step("a", "Marketing", "2026-10-06", status="done"),
             step("b", "Marketing", "2026-10-06", status="blocked")]
    assert due_steps(steps, TEAMS, TODAY) == []


def test_a_run_that_died_is_picked_up_again_but_a_live_one_is_not():
    now = datetime.now(timezone.utc)
    stale = now - timedelta(minutes=60)
    old = step("old", "Marketing", "2026-10-06", status="in_progress",
               updated_at=(now - timedelta(hours=3)).isoformat())
    live = step("live", "Marketing", "2026-10-06", status="in_progress",
                updated_at=(now - timedelta(minutes=5)).isoformat())
    assert [s["id"] for s in due_steps([old, live], TEAMS, TODAY, stale_before=stale)] == ["old"]


def test_earlier_dates_first_then_plan_order():
    steps = [step("c", "Sales", "2026-10-06", position=2),
             step("a", "Marketing", "2026-10-04", position=5),
             step("b", "Marketing", "2026-10-06", position=1)]
    assert [s["id"] for s in due_steps(steps, TEAMS, TODAY)] == ["a", "b", "c"]


def test_the_owner_is_matched_to_the_installed_team():
    teams = {t.lower(): t for t in TEAMS}
    assert owning_team("marketing", teams) == "Marketing"
    assert owning_team("Sales team", teams) == "Sales"
    assert owning_team("the Marketing department", teams) == "Marketing"
    assert owning_team("founder", teams) is None
    assert owning_team("Telemarketing", teams) is None        # a word, not a substring
    assert owning_team("", teams) is None


# ── what a team may do while nobody is watching ─────────────────────────────

def _agent(restricted=True, drafts=False):
    agent = EmployeeAgent.__new__(EmployeeAgent)
    agent.node = {"name": "Blake", "role": "content_writer"}
    agent._restricted = restricted
    agent._drafts_allowed = drafts
    return agent


def test_a_restricted_run_with_drafting_can_write_and_ask_but_not_act():
    agent = _agent(drafts=True)
    # send_outreach_email is here despite its name: its handler only raises an approval
    # and records the draft as not sent (read to the end, see base._DRAFTING_TOOLS).
    for drafting in ("write_social_posts", "write_email_sequence", "write_blog_post",
                     "publish_landing_page", "schedule_email_send", "request_approval",
                     "send_outreach_email"):
        assert agent._restricted_tool_allowed(drafting), drafting
    # What acts on the outside world directly stays out, drafting or not.
    for acting in ("use_external_tool", "launch_ads_campaign", "set_campaign_budget",
                   "enable_campaign", "launch_campaign", "add_to_outreach_campaign",
                   "push_leads_to_crm"):
        assert not agent._restricted_tool_allowed(acting), acting


def test_without_the_drafting_mark_the_old_boundary_is_unchanged():
    agent = _agent(drafts=False)
    assert not agent._restricted_tool_allowed("write_social_posts")
    assert not agent._restricted_tool_allowed("request_approval")
    assert agent._restricted_tool_allowed("recall")


def test_the_drafting_list_is_applied_by_the_tool_filter_too():
    tools = [{"function": {"name": n}} for n in
             ("write_social_posts", "use_external_tool", "recall", "schedule_email_send")]
    kept = {t["function"]["name"] for t in _agent(drafts=True)._apply_restriction(tools)}
    assert kept == {"write_social_posts", "recall", "schedule_email_send"}


# ── what the founder is told ────────────────────────────────────────────────

def test_the_update_says_what_is_done_what_waits_and_what_is_next():
    steps = [step("a", "Marketing", "2026-10-06", status="in_progress", title="Landing page"),
             step("b", "Sales", "2026-10-08", title="Outreach list")]
    steps[0]["title"], steps[1]["title"] = "Landing page", "Outreach list"
    result = {"status": "done", "summary": "The page is drafted with a sign-up form.",
              "needs_founder": "", "team": {"makers": ["Sage (demand gen specialist), Marketing"],
                                            "sections": "## From Sage\n\nThe page..."}}
    short, full = message({**steps[0], "team": "Marketing"}, result,
                          [{"title": "Publish landing page: Early access"}], steps)
    assert '"Landing page" is done' in short and "Sage" in short
    assert "Waiting for your yes" in short and "Publish landing page: Early access" in short
    assert 'Next: "Outreach list" on 2026-10-08 (Sales)' in short
    assert "## From Sage" in full and "## From Sage" not in short


def test_a_stuck_step_says_why_and_what_is_needed():
    s = step("a", "Marketing", "2026-10-06")
    short, _ = message({**s, "team": "Marketing"},
                       {"status": "blocked", "summary": "LinkedIn is not connected.",
                        "needs_founder": "Connect LinkedIn.", "team": {}}, [], [s])
    assert "is stuck" in short and "LinkedIn is not connected." in short
    assert "Needs you:* Connect LinkedIn." in short


def test_a_broken_status_line_is_nothing_not_a_guess():
    assert _json_object('```json\n{"status": "done", "summary": "ok"}\n```')["status"] == "done"
    assert _json_object('Done! {"status": "blocked", "summary": "x"} thanks')["status"] == "blocked"
    assert _json_object("all good") == {} and _json_object(None) == {}


# ── the plan as the founder sees it ─────────────────────────────────────────

def test_the_plan_card_is_the_record_with_every_step_its_day_and_its_owner():
    card = plan_card(
        {"name": "Product Launch", "target_date": "2026-10-12", "outcome": "Live and announced"},
        [{"title": "Announce", "due_date": "2026-10-12", "owner": "Marketing", "position": 2},
         {"title": "Landing page", "due_date": "2026-10-08", "owner": "Marketing", "position": 0},
         {"title": "Final product check", "due_date": None, "owner": "founder", "position": 1}])
    lines = card.splitlines()
    assert lines[0] == "**Product Launch** - Mon 12 Oct"
    assert "- **Thu 08 Oct** | Landing page | Marketing" in lines
    assert "- **Mon 12 Oct** | Announce | Marketing" in lines
    assert "- **-** | Final product check | founder" in lines      # no date is said, not invented
    assert lines.index("- **Thu 08 Oct** | Landing page | Marketing") < lines.index(
        "- **Mon 12 Oct** | Announce | Marketing")


def test_the_brief_names_the_teams_and_forbids_delegating_in_the_same_turn():
    brief = dated_outcome_brief(RouteDecision(action="chat", dated_outcome=True), None,
                                teams=["Marketing", "Sales"])
    assert "Marketing, Sales" in brief
    assert "do NOT call a delegate tool" in brief


def test_once_the_plan_is_on_screen_the_model_adds_only_what_a_record_cannot():
    dated = RouteDecision(action="chat", needs_tools=True, dated_outcome=True)
    after = dated_outcome_reply(dated, [{"type": "initiative_started"}], plan_shown=True)
    assert "Do NOT list it again" in after
    assert "WHAT YOU ASSUMED" in after and "you chose the day" in after


# ── a run that broke is not a result ────────────────────────────────────────

def test_a_team_run_that_broke_is_an_outcome_of_its_own():
    from app.agents.ceo.delegation_result import _delegation_outcome

    assert _delegation_outcome({"output": "I hit an error", "failed": True}, [], [], []) == "failed"
    assert _delegation_outcome({"output": "The page is drafted.", "failed": False}, [], [], []) == "delivered"


def test_a_step_whose_team_broke_is_blocked_with_the_reason_never_done(monkeypatch):
    from app.repositories import initiative_repository
    from app.services.company.initiative_runner import InitiativeRunner

    marked, told = [], []

    class FakeRepo:
        def set_step_status(self, step_id, company_id, status, reason=None):
            marked.append((status, reason))

    monkeypatch.setattr(initiative_repository, "InitiativeRepository", FakeRepo)
    runner = InitiativeRunner()

    def broke(company, step, all_steps):
        raise RuntimeError("Sales could not complete the run - it broke before producing the work.")

    monkeypatch.setattr(runner, "_run_team", broke)
    monkeypatch.setattr(runner, "_tell", lambda company, step, result, approvals, all_steps:
                        told.append(result))
    s = {**step("a", "Sales", "2026-10-06"), "team": "Sales"}
    assert runner._work({"id": "co"}, s, [s]) == "failed"
    assert marked[0][0] == "blocked" and "broke before producing the work" in marked[0][1]
    assert told[0]["status"] == "blocked"
