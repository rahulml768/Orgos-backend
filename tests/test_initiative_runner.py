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
            return {"id": step_id, "status": status}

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


# ── done is the work being there, not the team saying so ────────────────────
#
# Live, with nobody watching: "Draft launch announcement copy" came back "The launch
# announcement copy is now complete and ready for founder review" - no copy in the reply,
# no file, no approval - and the step was marked done.

CLAIM = {"status": "done", "summary": "copy is complete", "needs_founder": "",
         "team": {"makers": ["Taylor, Marketing"], "files": [],
                  "sections": "## From Taylor\n\nThe launch announcement copy is now complete."}}
REAL = {"status": "done", "summary": "copy written", "needs_founder": "",
        "team": {"makers": ["Taylor, Marketing"], "files": [],
                 "sections": "## From Taylor\n\nSubject: We are live\n\nToday Agentra opens..."}}


def _runner(monkeypatch, verdicts, second=None):
    from app.services.company import initiative_runner as mod

    runner = mod.InitiativeRunner()
    calls = {"checks": [], "corrections": []}

    def delivered(step, team, approvals, made=None):
        calls["checks"].append(team.get("sections"))
        return verdicts.pop(0)

    def run_team(company, step, all_steps, *, correction=""):
        calls["corrections"].append(correction)
        if isinstance(second, Exception):
            raise second
        return second

    monkeypatch.setattr(mod, "what_was_delivered", delivered)
    monkeypatch.setattr(runner, "_run_team", run_team)
    monkeypatch.setattr(runner, "_approvals_since", lambda company_id, since: [])
    return runner, calls


S = {**step("a", "Marketing", "2026-10-09"), "team": "Marketing",
     "title": "Draft launch announcement copy"}
NOW = datetime(2026, 10, 9, 9, tzinfo=timezone.utc)


def test_work_that_is_there_to_open_is_done_and_nobody_is_sent_back(monkeypatch):
    runner, calls = _runner(monkeypatch, [{"delivered": "the_work", "missing": []}])
    assert runner._made_good({"id": "co"}, S, [S], REAL, NOW) == REAL
    assert calls["corrections"] == []


def test_a_step_that_only_says_it_is_done_goes_back_once_with_what_is_missing(monkeypatch):
    runner, calls = _runner(
        monkeypatch,
        [{"delivered": "only_a_claim", "missing": ["the launch announcement copy"]},
         {"delivered": "the_work", "missing": []}], second=REAL)
    out = runner._made_good({"id": "co"}, S, [S], CLAIM, NOW)
    assert out["status"] == "done"
    assert "cannot open the work: the launch announcement copy" in calls["corrections"][0]
    # what the founder reads holds both runs, and the second check saw both
    assert "is now complete" in out["team"]["sections"] and "We are live" in out["team"]["sections"]
    assert "We are live" in calls["checks"][1]


def test_work_still_missing_after_one_more_go_is_stuck_and_says_what_is_missing(monkeypatch):
    runner, calls = _runner(
        monkeypatch,
        [{"delivered": "part", "missing": ["social posts", "email copy"]},
         {"delivered": "part", "missing": ["email copy"]}], second=CLAIM)
    out = runner._made_good({"id": "co"}, S, [S], CLAIM, NOW)
    assert out["status"] == "blocked" and len(calls["corrections"]) == 1      # once, not a loop
    assert out["summary"] == ("Marketing reported this finished, but the work is not there to "
                              "open: email copy. It was sent back once and is still missing.")


def test_a_second_run_that_breaks_leaves_the_step_stuck_not_done(monkeypatch):
    runner, calls = _runner(monkeypatch, [{"delivered": "only_a_claim", "missing": ["the copy"]}],
                            second=RuntimeError("Marketing could not complete the run"))
    out = runner._made_good({"id": "co"}, S, [S], CLAIM, NOW)
    assert out["status"] == "blocked" and "the copy" in out["summary"]


def test_a_step_already_stuck_is_not_checked(monkeypatch):
    runner, calls = _runner(monkeypatch, [])
    stuck = {"status": "blocked", "summary": "Gmail is not connected", "team": {}}
    assert runner._made_good({"id": "co"}, S, [S], stuck, NOW) == stuck
    assert calls["checks"] == []


def test_a_check_that_cannot_run_cannot_certify_delivery(monkeypatch):
    from app.services.company.initiative_runner import what_was_delivered
    from app.services.outreach import public_contacts

    monkeypatch.setattr(public_contacts, "_ask",
                        lambda system, user: (_ for _ in ()).throw(RuntimeError("model down")))
    assert what_was_delivered(S, CLAIM["team"], []) == {
        "delivered": "unverified", "missing": [], "unchecked": True}
    monkeypatch.setattr(public_contacts, "_ask", lambda system, user: {"delivered": "probably"})
    assert what_was_delivered(S, CLAIM["team"], [])["unchecked"] is True


def test_the_check_is_shown_the_reply_the_files_and_what_each_approval_holds(monkeypatch):
    import json as _json
    from app.services.company.initiative_runner import what_was_delivered
    from app.services.outreach import public_contacts

    seen = {}

    def ask(system, user):
        seen.update(_json.loads(user))
        return {"delivered": "part", "missing": [" email   copy "]}

    monkeypatch.setattr(public_contacts, "_ask", ask)
    team = {"sections": "## From Taylor\n\nAssets are attached.",
            "files": [{"name": "landing.html", "title": "Landing page", "report_type": "landing_page"}]}
    out = what_was_delivered(S, team, [{"type": "agent_review", "title": "Review assets",
                                        "payload": {"summary": "Social posts are attached."}}])
    assert out == {"delivered": "part", "missing": ["email copy"]}
    assert seen["step"] == "Draft launch announcement copy"
    assert seen["files_it_made"] == [{"name": "landing.html", "title": "Landing page", "type": "landing_page"}]
    assert "Social posts are attached." in seen["waiting_for_approval"][0]["holds"]


def test_the_step_brief_asks_for_the_work_itself():
    from app.services.company.initiative_runner import STEP_BRIEF
    assert "has to BE the work, not a note that it exists" in STEP_BRIEF


# ── what a director's specialists wrote reaches the founder ─────────────────
#
# Live: the content writer wrote the launch announcement, the director answered "the copy
# is now complete and ready for founder review", and the copy never left the department.

COPY = ("Subject: Agentra is live\n\nToday we open early access to the AI organization OS. "
        "Every campaign, email and post still waits for your approval before it goes out.")


def _delegated(deliverable, delegations):
    return [{"type": "department_delegated", "agent": "Taylor", "role": "marketing_director",
             "department": "Marketing", "deliverable": deliverable, "delegations": delegations}]


def test_work_the_director_only_mentioned_is_shown_under_who_wrote_it():
    from app.services.company.promise_work import team_work

    team = team_work(_delegated(
        "The launch announcement copy is now complete and ready for founder review.",
        [{"to": "content_writer", "name": "Blake", "output": COPY},
         {"to": "brand_voice_specialist", "name": "Skylar", "output": "ok"}]))      # too short to be work
    assert "### Blake (content writer) wrote\n\nSubject: Agentra is live" in team["sections"]
    assert "Skylar" not in team["sections"]
    assert team["makers"] == ["Taylor (marketing director), Marketing"]


def test_work_the_director_already_passed_on_is_not_printed_twice():
    from app.services.company.promise_work import team_work

    team = team_work(_delegated(f"Here is the announcement.\n\n{COPY}",
                                [{"to": "content_writer", "name": "Blake", "output": COPY}]))
    assert team["sections"].count("Agentra is live") == 1


def test_a_specialists_own_specialist_is_carried_too_and_each_once():
    from app.services.company.promise_work import specialists_work

    inner = "A second piece of work, written by somebody the writer handed part of the job to, in full."
    out = specialists_work([{"to": "content_writer", "name": "Blake", "output": COPY,
                             "delegations": [{"to": "seo_specialist", "name": "Riley", "output": inner},
                                             {"to": "editor", "name": "Sam", "output": COPY}]}], "Done.")
    assert [who for who, _ in out] == ["Blake (content writer)", "Riley (seo specialist)"]


def test_a_team_that_says_it_could_not_is_believed_and_not_sent_back(monkeypatch):
    """Live: asked to refine drafts nobody on the team could read, three specialists said
    so; sent back for 'the work itself', the director returned five briefs made from
    nothing and the step was marked done."""
    runner, calls = _runner(monkeypatch, [
        {"delivered": "could_not", "missing": ["the text of the 61 drafts - nobody can read them"]}])
    honest = {"status": "done", "summary": "", "needs_founder": "",
              "team": {"makers": ["Taylor"], "files": [], "sections": "We cannot read the drafts."}}
    out = runner._made_good({"id": "co"}, S, [S], honest, NOW)
    assert out["status"] == "blocked" and calls["corrections"] == []          # not asked again
    assert out["summary"] == ("Marketing could not do this: the text of the 61 drafts - nobody "
                              "can read them.")
    assert out["needs_founder"] == "the text of the 61 drafts - nobody can read them"


def test_being_sent_back_comes_with_the_honest_way_out(monkeypatch):
    runner, calls = _runner(monkeypatch, [{"delivered": "only_a_claim", "missing": ["the copy"]},
                                          {"delivered": "the_work", "missing": []}], second=REAL)
    runner._made_good({"id": "co"}, S, [S], CLAIM, NOW)
    assert "say exactly what, and stop" in calls["corrections"][0]
    assert "work made up to fill the gap is the wrong one" in calls["corrections"][0]


def test_a_team_that_stopped_short_of_its_own_work_is_sent_back_to_do_it(monkeypatch):
    """Live: asked to rank nine accounts by how likely each is to yield a contact, the
    researcher scored what was on file and the director wrote that the rest "still needs
    fresh external research". Read as could_not, the step stuck and the founder was asked to
    do research the researcher has a tool for."""
    runner, calls = _runner(monkeypatch, [
        {"delivered": "stopped_short", "missing": ["research on the seven unscored accounts"]},
        {"delivered": "the_work", "missing": []}], second=REAL)
    out = runner._made_good({"id": "co"}, S, [S], CLAIM, NOW)
    assert out["status"] == "done" and len(calls["corrections"]) == 1
    sent_back = calls["corrections"][0]
    assert "It said this is still needed: research on the seven unscored accounts" in sent_back
    assert "That is the team's own work - do it now, with the team's own tools" in sent_back
    assert "say exactly what, and stop" in sent_back            # the honest way out stays


def test_stopping_short_twice_is_stuck_and_says_what_was_not_done(monkeypatch):
    runner, calls = _runner(monkeypatch, [
        {"delivered": "stopped_short", "missing": ["research on the seven accounts"]},
        {"delivered": "stopped_short", "missing": ["research on three accounts"]}], second=CLAIM)
    out = runner._made_good({"id": "co"}, S, [S], CLAIM, NOW)
    assert out["status"] == "blocked" and len(calls["corrections"]) == 1
    # Said as what happened: it stopped, and this is what it still needs - not "the work is not there".
    assert out["summary"] == "Marketing stopped before finishing this, twice. Still needed: research on three accounts."


def test_a_team_that_finds_on_the_second_try_it_cannot_is_said_to_have_not_finished(monkeypatch):
    runner, calls = _runner(monkeypatch, [
        {"delivered": "stopped_short", "missing": ["a logo file"]},
        {"delivered": "could_not", "missing": ["the company's own logo file - none is on file"]}], second=CLAIM)
    out = runner._made_good({"id": "co"}, S, [S], CLAIM, NOW)
    assert out["summary"] == "Marketing could not finish this: the company's own logo file - none is on file."
    assert out["needs_founder"] == "the company's own logo file - none is on file"


def test_the_check_offers_stopped_short_beside_could_not(monkeypatch):
    from app.services.company.initiative_runner import DELIVERED, what_was_delivered
    from app.services.outreach import public_contacts

    seen = {}
    monkeypatch.setattr(public_contacts, "_ask",
                        lambda system, user: seen.update(system=system) or {
                            "delivered": "stopped_short", "missing": ["the rest of the list"]})
    assert what_was_delivered(S, CLAIM["team"], []) == {
        "delivered": "stopped_short", "missing": ["the rest of the list"]}
    assert DELIVERED.index("stopped_short") < DELIVERED.index("could_not")
    assert "out of the team's reach" in seen["system"]
    assert "something it can get or do itself" in seen["system"]



def test_the_teams_files_become_links_to_the_app_file_page():
    from app.services.company.initiative_runner import file_links_markdown
    out = file_links_markdown([
        {"report_id": "r1", "name": "ad copy.html", "title": "Ad copy [v2]", "format": "html"},
        {"report_id": "r1", "name": "ad copy.html", "title": "Ad copy", "format": "html"},   # same file again
        {"report_id": "r2", "name": "table.xlsx", "title": None, "format": "xlsx"},
        {"name": "no-report.txt"},
    ])
    lines = out.splitlines()
    assert lines[0] == "**Open the files**"
    assert len(lines) == 3
    assert "/deliverable?report=r1&name=ad+copy.html" in lines[1]
    assert "Ad copy (v2) (HTML)" in lines[1]
    assert "(XLSX)" in lines[2]
    assert file_links_markdown([]) == ""


def test_a_step_sent_back_keeps_its_work_item_so_it_can_be_settled(monkeypatch):
    """Measured: Noa's step was sent back, ended blocked, and its Work item stayed
    in_progress - the merged result had dropped work_task_id, so nothing settled it."""
    first = {**CLAIM, "team": {**CLAIM["team"], "work_task_id": "task-1"}}
    for verdicts, second in (
        ([{"delivered": "only_a_claim", "missing": ["the copy"]},
          {"delivered": "the_work", "missing": []}], REAL),                       # done
        ([{"delivered": "part", "missing": ["email copy"]},
          {"delivered": "part", "missing": ["email copy"]}], CLAIM),              # still missing
        ([{"delivered": "only_a_claim", "missing": ["the copy"]}],
         {"status": "blocked", "summary": "Gmail is not connected", "team": {}}),  # blocked
    ):
        runner, _ = _runner(monkeypatch, verdicts, second=second)
        out = runner._made_good({"id": "co"}, S, [S], first, NOW)
        assert out["team"]["work_task_id"] == "task-1", out["status"]


# ── The check sees what the workspace gained while the step ran, and is told what it cut ──

def test_images_and_documents_made_during_the_step_reach_the_check(monkeypatch):
    """Four images made for "two teaser graphics" and an SEO report made for "an SEO audit"
    were judged not there - the check saw only the files the hand-off listed."""
    import json as _json
    from app.services.company.initiative_runner import what_was_delivered
    from app.services.outreach import public_contacts
    seen = {}
    monkeypatch.setattr(public_contacts, "_ask",
                        lambda system, user: seen.update(system=system, **_json.loads(user))
                        or {"delivered": "the_work", "missing": []})
    made = [{"kind": "image", "for": "linkedin", "shows": "a runner on a wet street"},
            {"kind": "document", "name": "SEO report", "opens_with": "Title tags..."}]
    out = what_was_delivered(S, {"sections": "Done.", "files": []}, [], made)
    assert out["delivered"] == "the_work"
    assert seen["made_while_this_step_ran"] == made
    assert "made_while_this_step_ran" in seen["system"]


def test_a_long_reply_is_marked_where_the_check_cut_it(monkeypatch):
    import json as _json
    from app.services.company.initiative_runner import what_was_delivered
    from app.services.outreach import public_contacts
    seen = {}
    monkeypatch.setattr(public_contacts, "_ask",
                        lambda system, user: seen.update(_json.loads(user))
                        or {"delivered": "the_work", "missing": []})
    what_was_delivered(S, {"sections": "x" * 12000, "files": []}, [])
    assert len(seen["the_team_wrote"]) == 9000
    assert "12000 characters written" in seen["the_team_wrote_cut_here_by_this_check"]
    what_was_delivered(S, {"sections": "short", "files": []}, [])
    assert "the_team_wrote_cut_here_by_this_check" not in seen or len(seen["the_team_wrote"]) == 5


def test_only_a_real_workspace_is_read_for_what_was_made():
    from app.services.company.initiative_runner import InitiativeRunner
    assert InitiativeRunner._made_since("co", NOW) == []


def test_what_was_made_is_read_as_documents_and_images(monkeypatch):
    from app.services.company.initiative_runner import InitiativeRunner

    class Q:
        def __init__(self, rows): self.rows = rows
        def __getattr__(self, name): return lambda *a, **k: self
        def execute(self): return type("R", (), {"data": self.rows})()

    tables = {"company_documents": [{"name": "SEO report", "category": "report",
                                     "extracted_text": "Title tags are missing on 4 pages"}],
              "creative_assets": [{"prompt": "a runner on a wet street", "platform": "linkedin",
                                   "style": "photo", "asset_type": "image"}]}
    fake = type("S", (), {"table": lambda self, name: Q(tables[name])})()
    monkeypatch.setattr("app.db.client.supabase", fake)
    made = InitiativeRunner._made_since("00000000-0000-4000-8000-000000000001", NOW)
    assert made[0] == {"kind": "document", "name": "SEO report", "type": "report",
                       "opens_with": "Title tags are missing on 4 pages"}
    assert made[1]["kind"] == "image" and made[1]["for"] == "linkedin"
