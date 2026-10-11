"""The plan the founder was shown is the plan the team works to - and it starts itself."""

from datetime import datetime, timedelta, timezone

import pytest

from app.services.departments import founder_plan as fp
from app.services.departments import mission

NOW = datetime(2026, 10, 12, 6, 0, tzinfo=timezone.utc)          # a Monday
OPENS = datetime(2026, 10, 12, 2, 30, tzinfo=timezone.utc)       # Monday 08:00 in Kolkata

PLAN = {
    "headline": "In a month Acme has its first sign-ups.",
    "focus": {"goal": "Early sign-ups", "measure": "demo requests", "target": None},
    "weeks": [
        {"week": 1, "theme": "Foundations", "tasks": [
            {"task": "Write the first founder-led blog post.", "owner": "Blake",
             "role": "Content & copywriting", "department": "Marketing", "needs_approval": True,
             "why": "It is what every later post links to."},
            {"task": "Design a LinkedIn carousel of five slides.", "owner": "Jordan",
             "role": "Creative Designer", "department": "Marketing", "needs_approval": True},
            {"task": "Read the site's analytics and say what is found.", "owner": "Noa",
             "role": "Marketing Analyst", "department": "Marketing", "needs_approval": False},
        ]},
        {"week": 2, "theme": "Outreach", "tasks": [
            {"task": "Identify thirty companies to write to.", "owner": "Jordan",
             "role": "Sales Development Rep", "department": "Sales", "needs_approval": False},
            {"task": "Schedule three LinkedIn posts.", "owner": "Quinn",
             "role": "Social Media Manager", "department": "Marketing", "needs_approval": True},
        ]},
    ],
}
TEAM = [{"name": "Blake", "role": "content_writer", "owns": "writes"},
        {"name": "Jordan", "role": "creative_designer", "owns": "designs"},
        {"name": "Noa", "role": "marketing_analyst", "owns": "counts"},
        {"name": "Quinn", "role": "social_media_manager", "owns": "posts"}]
DAYS = ["2026-10-12", "2026-10-13", "2026-10-14"]


def shown(**over):
    return {"session_id": "plan-thread", "plan": PLAN, "written_at": NOW - timedelta(minutes=5),
            "pending_since": NOW - timedelta(minutes=9), "failed": False, **over}


def took(week, settled=(), *, at):
    return {"created_at": at.isoformat(),
            "payload": {"plan": {"week": week, "settled": list(settled)}}}


# ── reading it ──────────────────────────────────────────────────────────────

def test_a_task_is_named_by_its_place_in_the_plan_and_belongs_to_one_department():
    mine = fp.tasks_of(PLAN, "marketing")
    assert [t["id"] for t in mine] == ["w1.1", "w1.2", "w1.3", "w2.2"]
    assert mine[0]["for"] == "Blake (Content & copywriting)"
    assert mine[0]["shown_to_the_founder_before_it_goes_out"] is True
    assert [t["id"] for t in fp.tasks_of(PLAN, "Sales")] == ["w2.1"]
    assert fp.tasks_of({}, "Marketing") == [] and fp.tasks_of(PLAN, "HR & People") == []


def test_the_first_review_takes_week_one_and_knows_the_plan_is_fresh():
    planned = fp.for_department("Marketing", shown(), [], NOW, OPENS)
    assert (planned["week"], planned["of"], planned["theme"]) == (1, 2, "Foundations")
    assert [t["id"] for t in planned["this_week"]] == ["w1.1", "w1.2", "w1.3"]
    assert planned["earlier"] == [] and planned["others"] == []
    assert planned["just_written"] is True and planned["session_id"] == "plan-thread"
    # a day later nobody is sitting reading it: the review keeps to the founder's day
    late = fp.for_department("Marketing", shown(written_at=NOW - timedelta(hours=20)), [], NOW, OPENS)
    assert late["just_written"] is False and late["week"] == 1


def test_next_week_is_the_next_plan_week_and_what_never_started_is_still_owed():
    last_week = took(1, settled=["w1.1", "w1.2"], at=OPENS - timedelta(days=7))
    planned = fp.for_department("Marketing", shown(), [last_week], NOW, OPENS)
    assert planned["week"] == 2 and planned["just_written"] is False
    assert [t["id"] for t in planned["this_week"]] == ["w2.2"]
    assert [t["id"] for t in planned["earlier"]] == ["w1.3"]             # not started then, owed now
    assert planned["others"] == [{"department": "Sales", "for": "Jordan (Sales Development Rep)",
                                  "task": "Identify thirty companies to write to."}]
    assert planned["ids"] == {"w2.2", "w1.3"}


def test_a_second_look_in_the_same_week_is_the_same_plan_week():
    first_look = took(1, settled=["w1.1"], at=OPENS + timedelta(hours=1))
    planned = fp.for_department("Marketing", shown(), [first_look], NOW, OPENS)
    assert planned["week"] == 1
    assert [t["id"] for t in planned["this_week"]] == ["w1.2", "w1.3"]   # w1.1 is under way


def test_the_plan_ends_once_its_weeks_are_past_and_nothing_is_left_or_it_ran_long():
    done = [took(2, settled=["w1.1", "w1.2", "w1.3", "w2.2"], at=OPENS - timedelta(days=7))]
    assert fp.for_department("Marketing", shown(), done, NOW, OPENS) is None
    owing = [took(2, settled=["w1.1"], at=OPENS - timedelta(days=7))]
    catch_up = fp.for_department("Marketing", shown(), owing, NOW, OPENS)
    assert catch_up["week"] == 3 and catch_up["this_week"] == [] and len(catch_up["earlier"]) == 3
    long_gone = [took(4, settled=["w1.1"], at=OPENS - timedelta(days=7))]
    assert fp.for_department("Marketing", shown(), long_gone, NOW, OPENS) is None


def test_no_plan_or_a_department_that_does_not_take_it_is_no_plan():
    assert fp.for_department("Marketing", shown(plan=None), [], NOW, OPENS) is None
    assert fp.for_department("Marketing", {}, [], NOW, OPENS) is None
    # Sales acts on who the buyer is by writing to them; the plan's audience is Alex's guess
    assert fp.for_department("Sales", shown(), [], NOW, OPENS) is None
    assert fp.context(None) is None


def test_a_plan_being_written_is_waited_for_but_not_for_ever():
    writing = shown(plan=None, written_at=None)
    assert fp.being_written(writing, NOW) is True
    assert fp.being_written({**writing, "pending_since": NOW - timedelta(minutes=45)}, NOW) is False
    assert fp.being_written({**writing, "failed": True}, NOW) is False
    assert fp.being_written(shown(), NOW) is False                       # it is here
    assert fp.being_written({"session_id": None}, NOW) is False          # there is none


def test_the_director_is_shown_her_part_of_the_plan_and_nothing_else():
    last_week = took(1, settled=["w1.1", "w1.2"], at=OPENS - timedelta(days=7))
    planned = fp.for_department("Marketing", shown(), [last_week], NOW, OPENS)
    said = fp.context(planned)
    assert said["this_week_of_the_plan"]["week"] == 2
    assert [t["id"] for t in said["this_week_of_the_plan"]["tasks"]] == ["w2.2"]
    assert [t["id"] for t in said["from_earlier_weeks_not_yet_started"]] == ["w1.3"]
    assert "thirty companies" not in str(said)                           # Sales' task
    assert "the founder a plan" in said["what_this_is"]
    assert "the_founder_is_reading_it_now" not in said                   # written a week ago
    fresh = fp.context(fp.for_department("Marketing", shown(), [], NOW, OPENS))
    assert "reading this plan as you decide" in fresh["the_founder_is_reading_it_now"]


# ── what code allows of her answer ──────────────────────────────────────────

RAW = {
    "mission": "Week one's work is ready to read.",
    "plan": [
        {"plan_task": "w1.1", "start": "this_week", "who": "content_writer",
         "what": "Write the founder-led blog post in full", "done_when": "the post is in the reply",
         "day": "2026-10-13"},
        {"plan_task": "W1.2", "start": "this_week", "who": "Jordan, creative_designer",
         "what": "", "done_when": "", "day": "someday"},
        {"plan_task": "w1.3", "start": "cannot_be_made_yet", "who": "marketing_analyst",
         "why": "Analytics has to be connected by the owner first."},
        {"plan_task": "w1.1", "start": "cannot_be_made_yet", "why": "said twice - the first stands"},
        {"plan_task": "w9.9", "start": "this_week", "who": "content_writer",
         "what": "A task the plan does not have", "done_when": "x", "day": "2026-10-12"},
        "not an entry"],
    "work": [
        {"who": "social_media_manager", "this_week": "work", "what": "Draft three more posts for later",
         "done_when": "three drafts", "waits_on": "a_channel", "day": "2026-10-14"},
        {"who": "marketing_analyst", "this_week": "work", "what": "Rank the existing drafts by strength",
         "done_when": "a ranked list", "waits_on": "nothing", "day": "2026-10-14"},
        {"who": "content_writer", "this_week": "nothing", "what": "the plan gave him the post"}]}
HOLDS = {"an_open_decision": "a decision that is not Marketing's",
         "a_channel": "a channel to publish on"}
OPTIONS = ("nothing", "a_channel", "an_open_decision")
TASKS = {t["id"]: t for t in fp.tasks_of(PLAN, "Marketing") if t["week"] == 1}


def validated(raw=RAW, **more):
    return mission.validated_week(raw, TEAM, DAYS, 5, options=OPTIONS, holds=HOLDS,
                                  plan_tasks=TASKS, **more)


def test_the_plans_tasks_are_work_for_the_people_named_and_come_first():
    week = validated()
    assert [(w["who"], w.get("plan_task"), w["day"]) for w in week["work"]] == [
        ("Blake", "w1.1", "2026-10-13"),
        ("Jordan", "w1.2", "2026-10-12"),            # "someday" is no day: the first one left
        ("Noa", None, "2026-10-14")]                 # the people's list, after the plan's
    # an entry that left `what` out is the plan's own task, not an empty one
    assert week["work"][1]["what"] == "Design a LinkedIn carousel of five slides."
    assert week["work"][1]["done_when"] == "the finished work is there to read, in full"
    # a result with nowhere to publish holds ordinary work - never a task they were shown
    assert [(h["who"], h["waits_on"]) for h in week["held"]] == [("Quinn", "a channel to publish on")]
    assert week["not_started"] == [
        {"plan_task": "w1.3", "why": "Analytics has to be connected by the owner first."}]
    assert not any("w9.9" in str(item) for item in week["work"] + week["not_started"])


def test_someone_the_plan_gave_work_to_is_not_given_the_same_work_again():
    """Answering for every person, the director wrote the plan's task out a second time."""
    raw = {**RAW, "work": RAW["work"] + [
        {"who": "content_writer", "this_week": "work", "what": "Finish the founder-led blog post draft",
         "done_when": "the draft is finished", "waits_on": "nothing", "day": "2026-10-12"},
        {"who": "creative_designer", "this_week": "work", "what": "Create the carousel visuals",
         "done_when": "five slides", "waits_on": "nothing", "day": "2026-10-13"}]}
    week = validated(raw)
    assert [(w["who"], w.get("plan_task")) for w in week["work"]] == [
        ("Blake", "w1.1"), ("Jordan", "w1.2"), ("Noa", None)]
    # with no plan there is nobody the plan gave work to, and the same list stands as it is
    plain = mission.validated_week(raw, TEAM, DAYS, 5, options=OPTIONS, holds=HOLDS)
    assert [w["who"] for w in plain["work"]] == ["Noa", "Blake", "Jordan"]


def test_a_plan_written_minutes_ago_starts_today():
    week = validated(plan_day="2026-10-12")
    assert [(w["who"], w["day"]) for w in week["work"]] == [
        ("Blake", "2026-10-12"), ("Jordan", "2026-10-12"), ("Noa", "2026-10-14")]


def test_one_person_may_carry_two_of_the_plans_tasks_and_the_week_has_a_limit():
    raw = {"mission": "m", "plan": [
        {"plan_task": "w1.1", "start": "this_week", "who": "content_writer",
         "what": "Write the founder-led blog post", "done_when": "it is written"},
        {"plan_task": "w1.2", "start": "this_week", "who": "content_writer",
         "what": "Write the words for the carousel", "done_when": "five slides of copy"},
        {"plan_task": "w1.3", "start": "this_week", "who": "nobody_we_have",
         "what": "Read the analytics and report", "done_when": "a report"}]}
    week = validated(raw)
    assert [(w["who"], w["plan_task"]) for w in week["work"]] == [("Blake", "w1.1"), ("Blake", "w1.2")]
    assert week["not_started"] == [
        {"plan_task": "w1.3", "why": "nobody on the team was named for it"}]
    full = mission.validated_week(raw, TEAM, DAYS, 1, options=OPTIONS, holds=HOLDS, plan_tasks=TASKS)
    assert [w["plan_task"] for w in full["work"]] == ["w1.1"]
    assert {"plan_task": "w1.2", "why": "this week is already full - it comes first next week"} in (
        full["not_started"])


def test_the_plans_work_is_not_dropped_for_want_of_a_mission_sentence():
    raw = {**RAW, "mission": ""}
    assert validated(raw)["work"] == [] and validated(raw)["mission"] == ""
    week = validated(raw, plan_mission="Week 1 of the founder's plan: Foundations")
    assert week["mission"] == "Week 1 of the founder's plan: Foundations" and len(week["work"]) == 3
    # work that is all the director's own still needs her sentence
    own = {"mission": "", "work": RAW["work"]}
    assert validated(own, plan_mission="Week 1 of the founder's plan")["work"] == []


def test_without_a_plan_the_week_is_held_exactly_as_before():
    week = mission.validated_week(RAW, TEAM, DAYS, 5, options=OPTIONS, holds=HOLDS)
    assert [w["who"] for w in week["work"]] == ["Noa"]
    assert [h["who"] for h in week["held"]] == ["Quinn"]
    assert "not_started" not in week and "plan_task" not in str(week)


def test_the_plan_is_asked_for_only_where_there_is_one():
    kwargs = dict(ground="G ", worth="W ", waits=[("nothing", "n")], never="N", max_items=5)
    with_plan = mission.week_brief(**kwargs, planned=True)
    assert "THE FOUNDER HAS ALREADY BEEN SHOWN A PLAN" in with_plan
    assert "Having nowhere to publish is not that" in with_plan
    assert "One person may be given more than one of them" in with_plan
    assert "never use that list to replace a task of the plan" in with_plan
    assert "SHOWN A PLAN" not in mission.week_brief(**kwargs)
    fields = mission.week_fields(OPTIONS, planned=True)
    assert fields.startswith('"plan": [{"plan_task": "its id", "start": "this_week|cannot_be_made_yet"')
    assert fields.index('"plan"') < fields.index('"work"')          # the plan before the people
    assert "plan" not in mission.week_fields(OPTIONS)


def test_what_is_recorded_is_which_week_it_was_and_which_tasks_were_started():
    planned = fp.for_department("Marketing", shown(), [], NOW, OPENS)
    assert fp.progress(planned, validated()) == {"week": 1, "settled": ["w1.1", "w1.2"]}
    # nothing started: the week still counts, and every task of it is still owed
    assert fp.progress(planned, {"mission": "", "work": []}) == {"week": 1, "settled": []}
    assert fp.progress(None, validated()) is None


# ── telling the founder ─────────────────────────────────────────────────────

def test_the_founder_is_told_what_became_of_each_thing_they_were_shown():
    last_week = took(1, settled=["w1.1"], at=OPENS - timedelta(days=7))
    planned = fp.for_department("Marketing", shown(), [last_week], NOW, OPENS)
    week = {"mission": "The carousel and the posts are ready to approve.", "held": [],
            "not_started": [{"plan_task": "w2.2",
                             "why": "LinkedIn has to be connected by the owner first"}],
            "work": [{"who": "Jordan", "role": "creative_designer", "what": "Design it",
                      "done_when": "x", "day": "2026-10-13", "plan_task": "w1.2"},
                     {"who": "Blake", "role": "content_writer", "what": "Rank the drafts",
                      "done_when": "y", "day": "2026-10-14"}]}
    text = fp.said("Marketing", "Taylor", planned, week,
                   {"initiative_id": "i1", "name": "Marketing - week of 12 Oct", "why": ""})
    assert text.startswith("*Week 2 of your plan - Marketing has started*")
    assert "Taylor took it as this week's mission: The carousel" in text
    assert "- 2026-10-13 - Jordan: Design a LinkedIn carousel of five slides." in text
    assert "*From your plan, not started yet* - with Taylor's reason:" in text
    assert ("- Quinn (Social Media Manager): Schedule three LinkedIn posts. "
            "_(LinkedIn has to be connected by the owner first)_") in text
    # a task nobody answered for is said to have no reason, not given one
    assert "- Noa (Marketing Analyst): Read the site's analytics and say what is found. _(no reason given)_" in text
    assert "*Also this week, not in your plan*" in text and "Blake: Rank the drafts" in text
    assert 'lands in "Marketing - week of 12 Oct"' in text
    assert "not Marketing's:*\n- Jordan (Sales Development Rep) (Sales): Identify thirty" in text


def test_a_week_that_could_not_start_is_not_called_started():
    planned = fp.for_department("Marketing", shown(), [], NOW, OPENS)
    nothing = fp.said("Marketing", "Taylor", planned, {"mission": "", "work": [], "held": []}, None)
    assert nothing.startswith("*Week 1 of your plan - Marketing cannot start it yet*")
    assert "lands in" not in nothing
    week = validated()
    failed = fp.said("Marketing", "Taylor", planned, week, {"why": "5 plans are already running."})
    assert "cannot start it yet" in failed and "*Not started:* 5 plans are already" in failed
    assert "took it as this week's mission" not in failed
    # every task of the plan waits, and the week is carried by other work: that is said as
    # what it is, not as the plan having been taken
    meanwhile = fp.said("Marketing", "Taylor", planned, {
        "mission": "A competitor dossier is ready to read.", "held": [], "not_started": [
            {"plan_task": "w1.1", "why": "The owner has to connect the blog first."}],
        "work": [{"who": "Noa", "role": "marketing_analyst", "what": "Compile a competitor dossier",
                  "done_when": "it exists", "day": "2026-10-12"}]},
        {"initiative_id": "i1", "name": "Marketing - week of 12 Oct", "why": ""})
    assert meanwhile.startswith("*Week 1 of your plan - Marketing cannot start it yet*")
    assert "took it as this week's mission" not in meanwhile
    assert "*Meanwhile, this week* - from what the department's own numbers show:" in meanwhile
    assert "_(The owner has to connect the blog first.)_" in meanwhile
    assert 'lands in "Marketing - week of 12 Oct"' in meanwhile


class Messages:
    def __init__(self):
        self.rows = []

    def get_by_session(self, session_id):
        return [r for r in self.rows if r["session_id"] == session_id]

    def add(self, session_id, role, content, metadata=None):
        self.rows.append({"session_id": session_id, "role": role, "content": content,
                          "metadata": metadata or {}})
        return self.rows[-1]


def test_the_plans_thread_is_told_once_per_department_per_plan_week(monkeypatch):
    from app.repositories import chat_repository
    messages = Messages()
    monkeypatch.setattr(chat_repository, "ChatMessageRepository", lambda: messages)
    planned = fp.for_department("Marketing", shown(), [], NOW, OPENS)
    week = validated()
    assert fp.tell("co", "Marketing", "Taylor", planned, week, {"name": "Marketing - week"}) is True
    assert fp.tell("co", "Marketing", "Taylor", planned, week, {"name": "Marketing - week"}) is False
    assert len(messages.rows) == 1
    row = messages.rows[0]
    assert row["session_id"] == "plan-thread" and row["role"] == "assistant"
    assert row["metadata"] == {"proactive": True, "growth_plan_week": 1, "department": "Marketing"}
    assert fp.tell("co", "Marketing", "Taylor", None, week, None) is False        # no plan


def test_the_plan_closes_by_saying_what_starts_itself_and_what_does_not():
    assert fp.closing(PLAN).startswith(
        "**Week 1 starts on its own - you don't need to ask.** Marketing takes it")
    mixed = {"weeks": [{"tasks": [{"department": "Marketing", "task": "x"},
                                  {"department": "Sales", "task": "y"}]}]}
    line = fp.closing(mixed)
    assert line.startswith("**Marketing's part of week 1 starts on its own")
    assert "For Sales's part, say “start week 1”" in line
    only_sales = {"weeks": [{"tasks": [{"department": "Sales", "task": "y"}]}]}
    assert fp.closing(only_sales).startswith("**Say “start week 1”")
    for plan in (PLAN, mixed, only_sales, {}):
        assert "still waits for your OK" in fp.closing(plan)


# ── starting it ─────────────────────────────────────────────────────────────

def test_one_job_for_one_company_is_never_run_twice_at_once():
    from app.core import company_fanout as fanout
    from app.core.token_context import get_agent_ctx

    seen = {}

    def job():
        seen["whose"] = get_agent_ctx().company_id
        seen["again"] = fanout.run_one_now("department loop", "co-1", lambda: {"ran": 1})
        seen["other"] = fanout.run_one_now(
            "department loop", "co-2", lambda: {"whose": get_agent_ctx().company_id})
        seen["after"] = get_agent_ctx().company_id
        return {"weekly": 1}

    assert fanout.run_one_now("department loop", "co-1", job) == {"weekly": 1}
    assert seen["again"] is None                     # the same job, the same company: left
    assert seen["other"] == {"whose": "co-2"}        # another company is not held up
    # the work is counted against the company it is for, and the caller's own is put back
    assert (seen["whose"], seen["after"]) == ("co-1", "co-1") and get_agent_ctx() is None
    assert fanout.run_one_now("department loop", "co-1", lambda: None) == {}     # free again

    def broken():
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        fanout.run_one_now("initiative steps", "co-1", broken)
    assert fanout.run_one_now("initiative steps", "co-1", lambda: {"ok": 1}) == {"ok": 1}


def test_writing_the_plan_starts_week_one_and_a_failed_start_does_not_unwrite_it(monkeypatch):
    from app.services.company import growth_plan_service as gps

    messages, kicked = Messages(), []
    plan = {**PLAN, "weeks": [{**w, "tasks": [{**t, "owner_role": t["role"]} for t in w["tasks"]]}
                              for w in PLAN["weeks"]]}
    team = [{"name": t["owner"], "role": t["role"], "department": t["department"]}
            for w in PLAN["weeks"] for t in w["tasks"]]
    monkeypatch.setattr(gps, "_messages", lambda: messages)
    monkeypatch.setattr(gps, "_sessions", lambda: type("S", (), {"touch": lambda self, sid: None})())
    monkeypatch.setattr(gps, "_research_ready", lambda company_id: True)
    monkeypatch.setattr(gps, "gather", lambda company_id: {
        "company": {"name": "Acme"}, "team": team, "connected": []})
    monkeypatch.setattr(gps, "_plan", lambda evidence: plan)

    def kick(company_id):
        kicked.append(company_id)
        raise RuntimeError("the department loop is down")

    monkeypatch.setattr(fp, "kick", kick)
    gps._write_when_ready("co-1", "plan-thread")
    assert kicked == ["co-1"]
    written = [r for r in messages.rows if r["metadata"].get("growth_plan")]
    assert len(written) == 1
    assert "**Week 1 starts on its own - you don't need to ask.**" in written[0]["content"]
    assert "Say “start week 1”" not in written[0]["content"]
    # the start failing is a log line - the founder is not told their plan failed
    assert not any(r["metadata"].get("growth_plan_failed") for r in messages.rows)


def test_the_planner_is_told_that_connecting_an_account_is_the_founders_act():
    """Three real plans of three gave "set up Google Analytics" to a team member in week one -
    a task nobody on the team can do, at the top of the week that starts itself."""
    from app.services.company import growth_plan_service as gps
    assert "Connecting an account is the founder's own act too" in gps._PLANNER
    assert 'goes in "connect"' in gps._PLANNER


def test_the_kickoff_reviews_only_the_departments_that_take_the_plan(monkeypatch):
    from app.repositories import company_repository, department_repository
    from app.services.company import guardrail_service, initiative_runner
    from app.services.departments import marketing

    ran = []
    monkeypatch.setattr(guardrail_service.GuardrailService, "get_guardrails",
                        lambda self, company_id: {})
    monkeypatch.setattr(company_repository.CompanyRepository, "__init__", lambda self: None)
    monkeypatch.setattr(company_repository.CompanyRepository, "get_by_id",
                        lambda self, company_id: {"id": company_id, "name": "Acme"})
    monkeypatch.setattr(department_repository.DepartmentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(department_repository.DepartmentRepository, "get_by_company",
                        lambda self, company_id: [
                            {"id": "d1", "name": "Marketing"}, {"id": "d2", "name": "Sales"},
                            {"id": "d3", "name": "Marketing", "is_temporary": True}])
    monkeypatch.setattr(marketing.MarketingLoop, "run",
                        lambda self, company, dept, charter, guardrails, now:
                        ran.append(dept["id"]) or "weekly")
    monkeypatch.setattr(initiative_runner.InitiativeRunner, "run_for_company",
                        lambda self, company_id, limit=1, **more:
                        ran.append(("steps", limit)) or {"done": 2})
    out = fp.begin("co-1")
    assert ran == ["d1", ("steps", initiative_runner.MAX_STEPS_AT_KICKOFF)]
    assert out == {"department loop": {"weekly": 1}, "initiative steps": {"done": 2}}
