"""A director's week - the parts every department shares (departments/mission.py).

What a director makes of their numbers is a model's and is checked live. These cover what
code decides whatever the department: who is on the team and what each can produce, what is
allowed of the week that comes back, and how it is said to the founder. What Marketing and
Sales each add is covered in their own tests.
"""
from app.services.departments import mission
from app.services.departments.mission import (crafts, team_of, validated_week, week_brief,
                                              week_fields, week_lines)

NODES = [
    {"name": "Dana", "role": "sales_director", "system_prompt": "You are Dana, the Sales Director."},
    {"name": "Sam", "role": "sales_analyst",
     "system_prompt": ("You are Sam, the Sales Analyst. You live in the data - pipeline health "
                       "and forecasts. You surface what the numbers say. You never guess.")},
    {"name": "Jordan", "role": "sales_development_rep", "system_prompt": ""}]
OPTIONS = ("nothing", "a_thing_not_here", "an_open_decision")


class Agent:
    def __init__(self, names):
        self.names = names

    def _tools(self):
        return [{"type": "function", "function": {"name": n}} for n in self.names]


def tools(monkeypatch, by_role):
    from app.agents import registry
    monkeypatch.setattr(registry, "agent_for", lambda company_id, node: by_role[node["role"]])


# ── who is on the team ──────────────────────────────────────────────────────

def test_a_remit_is_what_the_brief_says_they_do_not_the_line_that_names_them():
    """"You are Sam, the Sales Analyst" was read as what Sam owns - his name and role, which
    the director is already shown - so she planned a week from job titles."""
    team = team_of(NODES, "sales_director")
    assert [t["name"] for t in team] == ["Sam", "Jordan"]             # the director plans, not works
    assert team[0]["owns"] == ("You live in the data - pipeline health and forecasts. "
                               "You surface what the numbers say.")
    assert team[1]["owns"] == "sales development rep"                 # no brief: the role
    assert "can_produce" not in team[0]                               # nobody looked


def test_what_a_teammate_can_produce_is_their_own_tools(monkeypatch):
    tools(monkeypatch, {
        "sales_analyst": Agent(["read_image", "sales_forecast", "win_loss_analysis"]),
        "sales_development_rep": Agent(["read_image", "build_lead_list"])})
    team = team_of(NODES, "sales_director", "co")
    # what everybody has is how work is done, not what it is
    assert team[0]["can_produce"] == ["sales forecast", "win loss analysis"]
    assert team[1]["can_produce"] == ["build lead list"]


def test_a_teammate_whose_tools_cannot_be_read_is_planned_for_from_the_remit(monkeypatch):
    class Broken:
        def _tools(self):
            raise RuntimeError("no such role")

    tools(monkeypatch, {"sales_analyst": Agent(["sales_forecast"]),
                        "sales_development_rep": Broken()})
    assert crafts(NODES[1:], "co") == {"sales_analyst": ["sales forecast"],
                                       "sales_development_rep": []}
    team = team_of(NODES, "sales_director", "co")
    assert "can_produce" not in team[1] and team[1]["owns"]


# ── what code allows of the week ────────────────────────────────────────────

def item(who, what, waits="nothing", **more):
    return {"who": who, "this_week": "work", "what": what, "done_when": "A page to read.",
            "waits_on": waits, "day": "2026-10-08", **more}


def test_the_department_says_which_answers_hold_an_item():
    team = team_of(NODES, "sales_director")
    raw = {"mission": "Know the pipeline by Sunday.",
           "work": [item("sales_analyst", "Count what moved this month"),
                    item("Jordan", "List who answers at each account", "a_thing_not_here"),
                    item("sales_analyst", "Draft the note for the decision", "an_open_decision"),
                    item("sales_analyst", "Something with no answer at all", "")]}
    held_by = {"a_thing_not_here": "a thing that is not here",
               "an_open_decision": "somebody else's decision"}
    week = validated_week(raw, team, ["2026-10-08"], 5, options=OPTIONS, holds=held_by)
    assert [w["what"] for w in week["work"]] == ["Count what moved this month"]
    assert [(h["who"], h["waits_on"]) for h in week["held"]] == [
        ("Jordan", "a thing that is not here"), ("Sam", "somebody else's decision"),
        ("Sam", "somebody else's decision")]            # no answer is read as waiting
    # the same answer goes ahead when the department says the thing is there
    there = validated_week(raw, team, ["2026-10-08"], 5, options=OPTIONS,
                           holds={"an_open_decision": "somebody else's decision"})
    assert [w["who"] for w in there["work"]] == ["Sam", "Jordan"]


def test_a_mission_needs_work_and_work_needs_a_mission():
    team = team_of(NODES, "sales_director")
    held = {"an_open_decision": "x"}
    only_held = {"mission": "Ship it.", "work": [item("sales_analyst", "Draft the long note",
                                                      "an_open_decision")]}
    assert validated_week(only_held, team, [], 5, options=OPTIONS, holds=held)["mission"] == ""
    no_mission = {"work": [item("sales_analyst", "Count what moved this month")]}
    assert validated_week(no_mission, team, [], 5, options=OPTIONS, holds=held)["work"] == []
    assert validated_week(None, team, [], 5, options=OPTIONS, holds=held) == {
        "mission": "", "work": [], "held": []}


# ── asking, and telling ─────────────────────────────────────────────────────

def test_the_mission_is_asked_for_after_the_items_it_is_made_of():
    """Asked first, the mission was a wish and the items were bent to fit it."""
    text = week_brief(ground="GROUND. ", worth="WORTH.\n", also="ALSO.\n", never="NEVER.",
                      waits=[("nothing", "usable now"), ("a_thing_not_here", "needs the thing")],
                      max_items=4)
    order = [text.index(part) for part in (
        "ONE PERSON AT A TIME", "GROUND.", "this_week is", "WORTH.", '"nothing" - usable now',
        '"a_thing_not_here" - needs the thing', "ALSO.", "THEN take the mission, last",
        "NEVER.", "At most 4 people")]
    assert order == sorted(order)
    assert '"waits_on": "nothing|a_thing_not_here|an_open_decision"' in week_fields(OPTIONS)
    assert week_fields(OPTIONS).index('"work"') < week_fields(OPTIONS).index('"mission"')


def test_the_founder_reads_the_mission_who_does_what_and_what_is_held():
    week = {"mission": "Know the pipeline.", "held": [
                {"who": "Jordan", "what": "List who answers", "waits_on": "a lead who has answered"}],
            "work": [{"who": "Sam", "role": "sales_analyst", "what": "Count what moved",
                      "done_when": "A page.", "day": "2026-10-08"}]}
    text = "\n".join(week_lines(week, {"initiative_id": "p", "why": ""}, "Dana"))
    assert "*This week's mission:* Know the pipeline." in text
    assert "- 2026-10-08 - Sam: Count what moved _(done when: A page.)_" in text
    assert "- Jordan: List who answers _(waits on a lead who has answered)_" in text
    stuck = "\n".join(week_lines(week, {"why": "Five plans are already running."}, "Dana"))
    assert "*Not started:* Five plans are already running." in stuck
    none = "\n".join(week_lines({"mission": "", "work": [], "held": []}, None, "Dana"))
    assert "none taken - Dana planned no work" in none
    assert week_lines(None, None, "Dana", weekly=False) == []       # not a weekly look


def test_marketing_and_sales_share_one_frame():
    from app.services.departments import marketing, sales_week

    assert marketing.validated_week.__module__ == "app.services.departments.marketing"
    assert marketing.team_of is mission.team_of and marketing.member_named is mission.member_named
    assert "ONE PERSON AT A TIME" in sales_week.brief(4)
    assert sales_week.WAITS_ON[0] == marketing.WAITS_ON[0] == mission.NOTHING


def test_an_item_next_to_standing_work_goes_ahead_only_when_it_makes_something_new():
    team = team_of(NODES, "sales_director")
    standing = ("the_count",)

    def near(what, job, output):
        return item("sales_analyst", what, nearest_standing_job=job, its_output=output)

    raw = {"mission": "Know the pipeline.", "work": [
        near("Count the stages again by hand", "the_count", mission.SAME),
        near("Say why the count says nothing moved", "the_count", mission.NEW),
        near("Something about nothing in particular", "none", ""),
        near("Something with no comparison at all", "", "")]}
    week = validated_week(raw, team, ["2026-10-08"], 5, options=OPTIONS,
                          holds={"an_open_decision": "x"}, standing=standing)
    assert [w["what"] for w in week["work"]] == ["Say why the count says nothing moved",
                                                "Something about nothing in particular"]
    assert [a["what"] for a in week["already"]] == ["Count the stages again by hand",
                                                    "Something with no comparison at all"]
    # a department with no standing work is asked nothing about it
    plain = validated_week(raw, team, ["2026-10-08"], 5, options=OPTIONS,
                           holds={"an_open_decision": "x"})
    assert "already" not in plain and len(plain["work"]) == 4
    assert "nearest_standing_job" not in week_fields(OPTIONS)
    assert '"its_output": "same_as_that_job|something_that_job_never_makes"' in week_fields(
        OPTIONS, standing)
