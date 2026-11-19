"""Marketing runs itself: its own numbers wake its director, who decides finding by finding.

What the director reads into the numbers is a model's and is checked live. These cover what
code decides: what is counted, what counts as a finding, which findings Marketing may act
on, how much it may write, that the week goes to the founder as one approval, and that a
finding already with Alex is not raised again.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.services.departments import loop as loop_mod
from app.services.departments import marketing as mod
from app.services.departments.charters import MARKETING, SALES, charter_for
from app.services.departments.marketing import (NO_CHANNEL, WAITING, WATCH, WEEKLY,
                                                MarketingLoop, campaign_of, covered, findings,
                                                last_week_lines, member_named, numbers_lines,
                                                read_state,
                                                team_of, validated_plan, validated_week,
                                                week_days)

NOW = datetime(2026, 10, 7, 12, tzinfo=timezone.utc)            # a Wednesday


def ago(days):
    return (NOW - timedelta(days=days)).isoformat()


def bundle(title, days, posts=("linkedin", "linkedin"), status="pending", **more):
    return {"type": "social_campaign", "status": status, "title": title, "created_at": ago(days),
            "payload": {"posts": [{"platform": p, "post_copy": "x"} for p in posts]}, **more}


# ── the charter ─────────────────────────────────────────────────────────────

def test_an_installed_marketing_team_works_under_the_marketing_charter():
    assert charter_for("Marketing") is MARKETING and charter_for("marketing team") is MARKETING
    assert charter_for("Sales") is SALES
    assert "a pile waiting for a yes is not helped by adding to it" in MARKETING.text()
    assert "Connecting or reconnecting an account" in MARKETING.text()
    assert MARKETING.closer_role == ""              # nobody here takes the pipeline's meetings


def test_the_marketing_director_carries_the_charter_into_every_conversation():
    import inspect
    from app.agents.marketing.director import MarketingDirector
    assert "MARKETING_CHARTER.text()" in inspect.getsource(MarketingDirector._role_brief)


# ── what is counted ─────────────────────────────────────────────────────────

ITEMS = [
    {"platform": "linkedin", "status": "published", "published_at": ago(2)},
    {"platform": "linkedin", "status": "published", "published_at": ago(40)},
    {"platform": "linkedin", "status": "scheduled", "scheduled_at": (NOW + timedelta(days=2)).isoformat()},
    {"platform": "linkedin", "status": "draft", "created_at": ago(10)},
    {"platform": "instagram", "status": "draft", "created_at": ago(3)},
    {"platform": "linkedin", "status": "cancelled", "created_at": ago(3)},
]


def test_marketings_position_is_counted_off_the_rows():
    state = read_state(["linkedin", "twitter"], ITEMS,
                       [bundle("Approve all: Launch week (2 posts)", 8),
                        bundle("Approve all: Old idea (1 posts)", 12, posts=("twitter",),
                               status="rejected", feedback="too  salesy", reviewed_at=ago(5))],
                       [{"source": "form", "captured_at": ago(1)},
                        {"source": "agent", "captured_at": ago(1)},      # Sales found this one
                        {"source": "form", "captured_at": ago(20)}], NOW)
    assert state["published_7d"] == 1 and state["published_ever"] == 2
    li = state["channels"]["linkedin"]
    assert li == {"published_7d": 1, "published_30d": 1, "last_published_days": 2,
                  "scheduled_ahead": 1, "waiting": 2}
    assert state["channels"]["twitter"]["last_published_days"] is None
    assert state["drafts"] == 2 and state["drafts_oldest_days"] == 10
    assert state["waiting"] == {"bundles": 1, "posts": 2, "oldest_days": 8, "distinct": 1,
                                "campaigns": ["launch week"]}
    assert state["turned_down"] == [{"campaign": "old idea", "on": ago(5)[:10],
                                     "founder_said": "too salesy"}]
    assert state["leads_7d"] == 1                    # marketing's own channels only


def test_two_bundles_of_the_same_campaign_are_one_piece_of_work():
    assert campaign_of("Approve all: Agentra LinkedIn Launch (3 posts)") == campaign_of(
        "Approve all: Agentra  LinkedIn Launch (2 posts)") == "agentra linkedin launch"
    state = read_state([], [], [bundle("Approve all: Launch (3 posts)", 8),
                                bundle("Approve all: Launch (2 posts)", 8),
                                bundle("Approve all: Launch Week (3 posts)", 7)], [], NOW)
    assert state["waiting"]["bundles"] == 3 and state["waiting"]["distinct"] == 2


# ── what a person in that seat would stop at ────────────────────────────────

def test_nothing_connected_is_the_first_thing_found_and_names_the_pile():
    """Live: sixty-one drafts and ten bundles, nothing ever published, no channel connected."""
    state = read_state([], [{"status": "draft", "created_at": ago(9)}] * 61,
                       [bundle("Approve all: Launch (3 posts)", 8)] * 10, [], NOW)
    found = findings(state, 7, 3)
    assert [f["id"] for f in found] == [NO_CHANNEL, WAITING]
    assert "61 drafts and 10 approval bundle(s) are already sitting with nowhere to go" in found[0]["what"]
    assert "9 of them repeat a campaign already in the list" in found[1]["what"]


def test_a_connected_channel_is_quiet_only_when_nothing_is_out_scheduled_or_waiting():
    quiet = read_state(["linkedin"], [{"platform": "linkedin", "status": "published",
                                       "published_at": ago(9)}], [], [], NOW)
    assert [f["id"] for f in findings(quiet, 7, 3)] == ["quiet:linkedin"]
    assert "nothing published for 9 days" in findings(quiet, 7, 3)[0]["what"]
    recent = read_state(["linkedin"], [{"platform": "linkedin", "status": "published",
                                        "published_at": ago(2)}], [], [], NOW)
    scheduled = read_state(["linkedin"], [{"platform": "linkedin", "status": "scheduled",
                                           "scheduled_at": (NOW + timedelta(days=1)).isoformat()}],
                           [], [], NOW)
    waiting = read_state(["linkedin"], [], [bundle("Approve all: Week (1 posts)", 1,
                                                   posts=("linkedin",))], [], NOW)
    for state in (recent, scheduled, waiting):
        assert findings(state, 7, 3) == []           # a day-old bundle is not a pile yet either
    never = read_state(["linkedin"], [], [], [], NOW)
    assert "has never had anything published" in findings(never, 7, 3)[0]["what"]


def test_the_lines_say_what_went_out_and_what_is_stuck():
    state = read_state([], [{"status": "draft", "created_at": ago(9)}],
                       [bundle("Approve all: Launch (3 posts)", 8, posts=("linkedin",) * 3)], [], NOW)
    lines = numbers_lines(state)
    assert lines[0] == "Connected channels: none - nothing can be published"
    assert "Published: 0 this week, 0 ever" in lines
    assert "Waiting for your yes: 1 bundle(s), 3 posts, the oldest for 8 days" in lines
    assert "Drafts never placed: 1, the oldest 9 days old" in lines


# ── what code allows of the decision ────────────────────────────────────────

FOUND = [{"id": NO_CHANNEL, "what": "No channel is connected."},
         {"id": WAITING, "what": "10 bundles have waited 8 days."},
         {"id": "quiet:linkedin", "channel": "linkedin", "what": "linkedin is quiet."},
         {"id": "quiet:twitter", "channel": "twitter", "what": "twitter is quiet."}]


def test_only_a_quiet_channel_can_be_acted_on_and_the_rest_goes_to_alex():
    plan = validated_plan({
        "read": "Nothing went out.",
        "findings": [{"id": NO_CHANNEL, "action": "act", "why": "connect LinkedIn"},
                     {"id": WAITING, "action": "ask_alex", "why": "approve one of the ten"},
                     {"id": "quiet:linkedin", "action": "act", "why": "nothing for 9 days"}],
        "posts": [{"channel": "linkedin", "about": "what an AI chief of staff does"},
                  {"channel": "facebook", "about": "a channel nobody acted on"},
                  {"channel": "linkedin", "about": ""}]}, FOUND, 5)
    assert plan["act"] == ["quiet:linkedin"]
    # "act" on something only the owner can do is a request, with the director's own words
    assert plan["ask"] == [{"id": WAITING, "why": "approve one of the ten"},
                           {"id": NO_CHANNEL, "why": "connect LinkedIn"}]
    assert plan["posts"] == [{"channel": "linkedin", "about": "what an AI chief of staff does"}]
    assert plan["wait"] == [{"id": "quiet:twitter", "why": "not answered for"}]


def test_posts_are_held_to_the_weekly_limit_and_a_channel_with_none_is_not_acted_on():
    raw = {"findings": [{"id": "quiet:linkedin", "action": "act", "why": "quiet"},
                        {"id": "quiet:twitter", "action": "act", "why": "quiet"}],
           "posts": [{"channel": "linkedin", "about": f"topic number {i}"} for i in range(6)]}
    plan = validated_plan(raw, FOUND, 2)
    assert len(plan["posts"]) == 2 and plan["act"] == ["quiet:linkedin"]
    assert {"id": "quiet:twitter", "why": "nothing was planned to post there"} in plan["wait"]
    used_up = validated_plan(raw, FOUND, 0)
    assert used_up["act"] == [] and used_up["posts"] == []
    assert {"id": "quiet:linkedin", "why": "this week's limit on posts is used"} in used_up["wait"]


def test_an_unusable_decision_starts_nothing():
    for raw in (None, {}, {"findings": "act on everything"}):
        plan = validated_plan(raw, FOUND, 5)
        assert plan["act"] == [] and plan["ask"] == [] and len(plan["wait"]) == 4


def test_done_is_the_week_waiting_for_the_founder_on_every_channel_acted_on():
    waiting = [{"type": "social_campaign", "payload": {"posts": [{"platform": "LinkedIn"}]}},
               {"type": "landing_page_publish", "payload": {"posts": [{"platform": "twitter"}]}}]
    assert covered(["linkedin", "twitter"], waiting) == ["twitter"]
    assert covered(["linkedin"], waiting) == []


# ── the loop around it ──────────────────────────────────────────────────────

class Store:
    def __init__(self):
        self.rows, self.recorded, self.amended, self.requests = {}, [], [], []
        self.wakes, self.answer = 0, None

    def latest(self, company_id, department, kind):
        return self.rows.get(kind)

    def recent_of_kind(self, company_id, department, kind, limit=4):
        return [r for r in [self.rows.get(kind), *getattr(self, "history", [])] if r][:limit]

    def answered(self, company_id, department, kind):
        return self.answer

    def answers(self, company_id, department):
        return []

    def open_requests(self, company_id):
        return self.requests

    def count_since(self, company_id, department, since, decision=None, kinds=None):
        self.counted_kinds = kinds
        return self.wakes

    def recent_work(self, company_id, days=14, department=None):
        return []

    def record(self, row):
        self.recorded.append(row)
        return {**row, "id": f"sig-{len(self.recorded)}"}

    def amend(self, signal_id, company_id, fields):
        self.amended.append((signal_id, fields))


DEPT = {"id": "d-mkt", "name": "Marketing"}
TEAM = [{"name": "Taylor", "role": "marketing_director", "node_type": "director"},
        {"name": "Reese", "role": "seo_specialist",
         "system_prompt": ("You are Reese, the SEO Specialist. You own organic search: audits, "
                           "keywords and on-page fixes. You never guess a ranking. More...")},
        {"name": "Blake", "role": "content_writer", "system_prompt": "You write long-form and copy."},
        {"name": "Quinn", "role": "social_media_manager"}]
COMPANY = {"id": "co", "name": "Agentra"}
REVIEWED = {"created_at": ago(1), "subject_ids": []}       # this week's review is done


@pytest.fixture
def wired(monkeypatch):
    from app.repositories import department_signal_repository

    store = Store()
    store.rows[WEEKLY] = REVIEWED
    state = {"store": store, "connected": [], "items": [], "approvals": [], "decide": {},
             "decided": [], "told": [], "work": None, "wrote": [], "opened": [], "closed": [],
             "shown": {}, "plan_told": []}
    # The founder's plan is read from a chat thread: none here unless a test puts one in
    # `shown`, and no test reads a real one.
    from app.services.departments import founder_plan
    monkeypatch.setattr(founder_plan, "thread", lambda company_id: {
        "session_id": None, "plan": None, "written_at": None, "pending_since": None,
        "failed": False, **state["shown"]})
    monkeypatch.setattr(founder_plan, "tell", lambda cid, dept, who, planned, week, opened:
                        state["plan_told"].append({"planned": planned, "week": week,
                                                   "opened": opened, "who": who}))
    from app.repositories import agent_repository
    monkeypatch.setattr(agent_repository.AgentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(agent_repository.AgentRepository, "get_by_department", lambda self, d: TEAM)
    monkeypatch.setattr(MarketingLoop, "_close_last_week", staticmethod(
        lambda cid, last_weekly: state["closed"].append(last_weekly) or state.get("before", [])))
    monkeypatch.setattr(MarketingLoop, "_open_week", staticmethod(
        lambda company, dept, week, now: state["opened"].append(week) or state.get(
            "opening", {"initiative_id": "init-9", "why": ""})))
    monkeypatch.setattr(department_signal_repository, "DepartmentSignalRepository", lambda: store)
    monkeypatch.setattr(MarketingLoop, "state", staticmethod(lambda cid, now: read_state(
        state["connected"], state["items"], state["approvals"], [], now)))
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_director", staticmethod(
        lambda dept, charter: {"name": "Taylor", "role": "marketing_director"}))

    def decide(self, company, dept, charter, director, st, found, earlier, posts_left, answer,
               *, team=None, days=None, max_items=5, planned=None):
        state["decided"].append({"found": [f["id"] for f in found], "posts_left": posts_left,
                                 "team": team, "days": days, "earlier": earlier,
                                 "planned": planned})
        return state["decide"]

    def write(self, company, dept, charter, director, plan, found, now):
        state["wrote"].append((plan["posts"], len(store.recorded)))
        return state["work"]

    monkeypatch.setattr(MarketingLoop, "_decide", decide)
    monkeypatch.setattr(MarketingLoop, "_write_week", write)
    monkeypatch.setattr(MarketingLoop, "results", staticmethod(lambda cid, rows: []))
    monkeypatch.setattr(MarketingLoop, "_tell", staticmethod(
        lambda company, dept, charter, director, st, found, plan, work, weekly, now, **more:
        state["told"].append({"plan": plan, "work": work, "weekly": weekly, **more})))
    return state


def run(now=NOW, company=COMPANY):
    return MarketingLoop(loop_mod.DepartmentLoop()).run(company, DEPT, MARKETING, {}, now)


def test_empty_weekly_decision_is_failed_and_retried_with_a_limit(wired):
    wired["store"].rows[WEEKLY] = {"created_at": ago(8)}
    assert run() == "failed"
    row = wired["store"].recorded[-1]
    assert row["outcome"] == "failed" and row["payload"]["attempt"] == 1
    row["created_at"] = NOW.isoformat()
    wired["store"].rows[WEEKLY] = row
    assert run(NOW + timedelta(minutes=5)) == "retry_wait"
    assert len(wired["decided"]) == 1
    assert run(NOW + timedelta(minutes=31)) == "failed"
    assert wired["store"].recorded[-1]["payload"]["attempt"] == 2
    assert len(wired["closed"]) == 1  # retry does not close this week's plan
    row["payload"]["attempt"] = 3
    assert run(NOW + timedelta(minutes=35)) == "retry_wait"


def test_partial_mission_save_is_not_reported_done(wired):
    wired["store"].rows[WEEKLY] = {"created_at": ago(8)}
    wired["decide"] = {"mission": "Improve the homepage message", "work": [{
        "who": "Blake", "what": "Rewrite the homepage introduction",
        "done_when": "Two paragraphs", "waits_on": "nothing"}]}
    wired["opening"] = {"initiative_id": "init-9", "why": "Its steps could not be recorded."}
    assert run() == "weekly"
    assert wired["store"].amended[-1][1]["outcome"] == "failed"
    fields = wired["store"].amended[-1][1]
    row = {**wired["store"].recorded[-1], **fields, "created_at": NOW.isoformat()}
    wired["store"].rows[WEEKLY] = row
    wired["opening"] = {"initiative_id": "init-9", "why": ""}
    assert run(NOW + timedelta(minutes=31)) == "weekly"
    assert wired["decided"][-1]["team"] is None
    assert len(wired["closed"]) == 1
    assert wired["opened"][-1]["mission"] == row["payload"]["mission"]
    assert wired["store"].amended[-1][1]["outcome"] == "done"


def test_empty_retry_keeps_existing_mission_and_plan_link(wired):
    wired["store"].rows[WEEKLY] = {"created_at": (NOW - timedelta(hours=1)).isoformat(),
        "outcome": "failed", "initiative_id": "init-9", "payload": {
            "attempt": 1, "mission": "Improve the homepage", "work": [{"what": "Rewrite it"}]}}
    assert run() == "failed"
    row = wired["store"].recorded[-1]
    assert row["initiative_id"] == "init-9"
    assert row["payload"]["mission"] == "Improve the homepage"
    assert wired["closed"] == []


def test_a_department_with_nothing_to_stop_at_wakes_nobody(wired):
    wired["connected"] = ["linkedin"]
    wired["items"] = [{"platform": "linkedin", "status": "published", "published_at": ago(1)}]
    assert run() == "quiet" and wired["decided"] == [] and wired["store"].recorded == []


def test_with_no_channel_and_a_pile_the_director_asks_and_nothing_is_written(wired):
    wired["approvals"] = [bundle("Approve all: Launch (3 posts)", 8)] * 10
    wired["decide"] = {"read": "Nothing has ever gone out.", "findings": [
        {"id": NO_CHANNEL, "action": "ask_alex", "why": "LinkedIn has to be connected by the owner."},
        {"id": WAITING, "action": "ask_alex", "why": "Approve one bundle or withdraw the rest."}]}
    assert run() == "escalate" and wired["wrote"] == []
    row = wired["store"].recorded[0]
    assert row["kind"] == WATCH and row["decision"] == "escalate"
    assert "LinkedIn has to be connected by the owner." in row["reason"]
    assert wired["store"].amended[0][1] == {"acted_on": [NO_CHANNEL, WAITING]}
    assert wired["told"][0]["plan"]["ask"][0]["id"] == NO_CHANNEL


def test_a_finding_already_with_alex_is_not_put_to_the_director_again(wired):
    wired["approvals"] = [bundle("Approve all: Launch (3 posts)", 8)]
    wired["store"].requests = [{"department": "Marketing", "acted_on": [NO_CHANNEL]},
                               {"department": "Sales", "acted_on": [WAITING]}]
    wired["decide"] = {"findings": [{"id": WAITING, "action": "wait", "why": "his to approve"}]}
    assert run() == "ignore"
    assert wired["decided"][0]["found"] == [WAITING]        # Sales' request holds nothing back


def test_a_quiet_channel_is_written_for_after_the_decision_is_on_record(wired):
    wired["connected"] = ["linkedin"]
    wired["decide"] = {"read": "LinkedIn has been silent.", "findings": [
        {"id": "quiet:linkedin", "action": "act", "why": "nothing has ever gone out"}],
        "posts": [{"channel": "linkedin", "about": "what approvals in Slack look like"}]}
    wired["work"] = {"status": "done", "why": "", "approvals": [{"id": "ap-1", "title": "Approve all"}],
                     "written": [], "to_check": [], "missing": []}
    assert run() == "existing"
    assert wired["wrote"] == [([{"channel": "linkedin", "about": "what approvals in Slack look like"}], 1)]
    row = wired["store"].recorded[0]
    assert row["decision"] == "existing" and row["acted_on"] == ["quiet:linkedin"]
    signal_id, fields = wired["store"].amended[0]
    assert signal_id == "sig-1" and fields["outcome"] == "done"
    assert fields["payload"]["approval_ids"] == ["ap-1"]     # what results are read back from


def test_the_same_findings_do_not_wake_the_director_twice(wired):
    wired["connected"] = ["linkedin"]
    wired["store"].rows[WATCH] = {"created_at": ago(0.2), "subject_ids": ["quiet:linkedin"],
                                  "recheck_after": (NOW + timedelta(days=2)).isoformat()}
    assert run() == "remembered" and wired["decided"] == []


def test_the_weekly_look_happens_with_nothing_found_and_reports_the_numbers(wired):
    wired["store"].rows[WEEKLY] = {"created_at": ago(8)}
    wired["connected"] = ["linkedin"]
    wired["items"] = [{"platform": "linkedin", "status": "published", "published_at": ago(1)}]
    wired["decide"] = {"read": "One post went out this week."}
    assert run() == "weekly"
    assert wired["store"].recorded[0]["kind"] == WEEKLY
    assert wired["told"][0]["weekly"] is True and wired["told"][0]["plan"]["read"] == "One post went out this week."


def test_in_the_weekly_look_a_question_is_a_request_of_its_own(wired):
    wired["store"].rows[WEEKLY] = None
    wired["decide"] = {"read": "Nothing can go out.", "findings": [
        {"id": NO_CHANNEL, "action": "ask_alex", "why": "Connect LinkedIn."}]}
    assert run() == "weekly"
    main, request = wired["store"].recorded
    assert main["kind"] == WEEKLY and main["decision"] == "ignore" and main["reason"] == "Nothing can go out."
    assert request["decision"] == "escalate" and request["acted_on"] == [NO_CHANNEL]
    assert request["payload"]["beside"] is True and "Connect LinkedIn." in request["reason"]


def test_a_director_woken_too_often_today_is_left_alone(wired):
    wired["store"].wakes = 4
    wired["approvals"] = [bundle("Approve all: Launch (3 posts)", 8)]
    assert run() == "wake_capped" and wired["decided"] == []
    # Mission step results are not wakes of the director.
    assert set(wired["store"].counted_kinds) == {WEEKLY, "MARKETING_PIPELINE"}


def test_a_run_that_breaks_is_recorded_as_stuck_not_as_done(wired, monkeypatch):
    wired["connected"] = ["linkedin"]
    wired["decide"] = {"findings": [{"id": "quiet:linkedin", "action": "act", "why": "quiet"}],
                       "posts": [{"channel": "linkedin", "about": "what Alex does all day"}]}
    monkeypatch.setattr(MarketingLoop, "_write_week",
                        lambda self, *a: (_ for _ in ()).throw(RuntimeError("writer down")))
    assert run() == "existing"
    assert wired["store"].amended[0][1]["outcome"] == "blocked"
    assert "writer down" in wired["told"][0]["work"]["why"]


# ── the work itself ─────────────────────────────────────────────────────────

def test_each_post_is_written_by_the_writers_own_tool_and_the_week_is_one_approval(monkeypatch):
    from app.agents import registry
    from app.repositories import agent_repository
    from app.services.company import initiative_runner

    calls = {"posts": [], "submitted": []}

    class Quinn:
        def _adapt_posts_for_platforms(self, args):
            calls["posts"].append((args["source_topic"], args["platforms"], self._task))
            if "nothing comes back" in args["source_topic"]:
                return {"success": True}, {"social_posts": []}
            return ({"success": True, "unsourced_claims": ["Trusted by 500 teams"]
                     if "claims" in args["source_topic"] else None},
                    {"social_posts": [{"platform": "linkedin", "copy": f"Post about {args['source_topic']}"}]})

        def _submit_campaign_for_approval(self, args):
            calls["submitted"].append(args)
            return {"success": True}, {}

    monkeypatch.setattr(registry, "agent_for", lambda cid, node: Quinn())
    monkeypatch.setattr(agent_repository.AgentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(agent_repository.AgentRepository, "get_by_department", lambda self, d: [
        {"role": "social_media_manager", "name": "Quinn"}])
    monkeypatch.setattr(initiative_runner.InitiativeRunner, "_approvals_since", staticmethod(
        lambda cid, since: [{"id": "ap-1", "type": "social_campaign", "title": "Approve all: week",
                             "payload": {"posts": [{"platform": "linkedin"}]}}]))
    plan = {"posts": [{"channel": "linkedin", "about": "approvals in Slack"},
                      {"channel": "linkedin", "about": "a post with claims"},
                      {"channel": "linkedin", "about": "nothing comes back for this"}]}
    out = MarketingLoop(loop_mod.DepartmentLoop())._write_week(
        COMPANY, DEPT, MARKETING, {"name": "Taylor"}, plan, FOUND, NOW)
    assert [c[1] for c in calls["posts"]] == [["linkedin"]] * 3          # one call per post
    assert calls["posts"][0][2] == "approvals in Slack - for linkedin"
    assert len(calls["submitted"]) == 1                                  # ONE approval
    sent = calls["submitted"][0]
    assert sent["campaign"] == "Marketing - week of 05 Oct" and len(sent["posts"]) == 2   # the Monday
    assert sent["posts"][0] == {"platform": "linkedin", "post_copy": "Post about approvals in Slack",
                                "scheduled_at": "asap", "title": "approvals in Slack"}
    assert out["status"] == "done" and out["missing"] == []
    assert out["to_check"] == [("a post with claims", "Trusted by 500 teams")]


def test_a_week_with_nothing_waiting_for_the_founder_is_not_done(monkeypatch):
    from app.agents import registry
    from app.repositories import agent_repository
    from app.services.company import initiative_runner

    class Quinn:
        def _adapt_posts_for_platforms(self, args):
            return {"success": True}, {"social_posts": [{"platform": "linkedin", "copy": "A post"}]}

        def _submit_campaign_for_approval(self, args):
            return {"error": "could not create approval"}, {}

    monkeypatch.setattr(registry, "agent_for", lambda cid, node: Quinn())
    monkeypatch.setattr(agent_repository.AgentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(agent_repository.AgentRepository, "get_by_department", lambda self, d: [
        {"role": "social_media_manager", "name": "Quinn"}])
    monkeypatch.setattr(initiative_runner.InitiativeRunner, "_approvals_since",
                        staticmethod(lambda cid, since: []))
    out = MarketingLoop(loop_mod.DepartmentLoop())._write_week(
        COMPANY, DEPT, MARKETING, {"name": "Taylor"},
        {"posts": [{"channel": "linkedin", "about": "approvals in Slack"}]}, FOUND, NOW)
    assert out["status"] == "blocked"
    assert out["why"] == "Nothing is waiting for approval for: linkedin (could not create approval)"


def test_a_team_with_nobody_who_writes_posts_says_so(monkeypatch):
    from app.repositories import agent_repository
    monkeypatch.setattr(agent_repository.AgentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(agent_repository.AgentRepository, "get_by_department", lambda self, d: [])
    out = MarketingLoop(loop_mod.DepartmentLoop())._write_week(
        COMPANY, DEPT, MARKETING, {"name": "Taylor"}, {"posts": [{"channel": "linkedin", "about": "x" * 10}]},
        FOUND, NOW)
    assert out["status"] == "blocked" and "Nobody in Marketing writes posts" in out["why"]


# ── where it plugs in ───────────────────────────────────────────────────────

def test_marketing_runs_its_own_loop_and_never_prepares_the_pipelines_meetings(monkeypatch):
    from app.repositories import department_repository
    from app.services.company import guardrail_service
    from app.services.departments import meetings

    ran = []
    monkeypatch.setattr(guardrail_service.GuardrailService, "get_guardrails",
                        lambda self, cid: {"monitoring_enabled": True})
    monkeypatch.setattr(department_repository.DepartmentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(department_repository.DepartmentRepository, "get_by_company",
                        lambda self, cid: [{"id": "d-mkt", "name": "Marketing"},
                                           {"id": "d-sales", "name": "Sales"}])
    monkeypatch.setattr(MarketingLoop, "run", lambda self, company, dept, charter, g, now:
                        ran.append(("marketing", dept["name"])) or "quiet")
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_weekly_or_watch",
                        lambda self, company, dept, charter, g, now:
                        ran.append(("sales", dept["name"])) or "quiet")
    monkeypatch.setattr(meetings.MeetingWork, "run", lambda self, company, dept, charter, now:
                        ran.append(("meetings", dept["name"])) or {})
    out = loop_mod.DepartmentLoop().run_for_company("co", company=COMPANY, now=NOW)
    assert ran == [("marketing", "Marketing"), ("sales", "Sales"), ("meetings", "Sales")]
    assert out == {"quiet": 2}


# ── the week's mission ──────────────────────────────────────────────────────

def test_the_team_is_who_is_installed_and_what_each_of_them_owns():
    team = team_of(TEAM, "marketing_director")
    assert [t["name"] for t in team] == ["Reese", "Blake", "Quinn"]        # not the director
    # Past the line that only names them: "You are Reese, the SEO Specialist" was read as
    # the remit, and told the director nothing about what Reese does.
    assert team[0] == {"name": "Reese", "role": "seo_specialist",
                       "owns": ("You own organic search: audits, keywords and on-page fixes. "
                                "You never guess a ranking.")}
    assert team[1]["owns"] == "You write long-form and copy."              # nothing to skip
    assert team[2]["owns"] == "social media manager"                       # no prompt: the role


def test_the_days_left_in_the_week_are_given_not_worked_out():
    from datetime import date
    assert week_days(date(2026, 10, 7)) == ["2026-10-07", "2026-10-08", "2026-10-09",
                                             "2026-10-10", "2026-10-11"]
    assert week_days(date(2026, 10, 11)) == ["2026-10-11"]                 # Sunday: today only


def test_work_goes_only_to_people_on_the_team_and_says_what_done_means():
    team = team_of(TEAM, "marketing_director")
    days = ["2026-10-07", "2026-10-08"]
    week = validated_week({"mission": "The site says what we do and who it is for.", "work": [
        {"who": "seo specialist", "what": "Audit the home page for what a visitor cannot tell",
         "done_when": "a list of fixes exists", "day": "2026-10-08", "waits_on": "nothing"},
        {"who": "Blake", "what": "Rewrite the home page headline and subhead", "waits_on": "nothing",
         "done_when": "two versions are written out", "day": "2026-12-25"},     # not this week
        {"who": "marketing_director", "what": "Do the strategy myself this week", "done_when": "x",
         "waits_on": "nothing"},
        {"who": "growth hacker", "what": "Somebody who is not on the team at all", "done_when": "x",
         "waits_on": "nothing"},
        {"who": "Quinn", "what": "A piece of work with no way to know it is finished", "done_when": "",
         "waits_on": "nothing"},
        {"who": "Reese", "what": "Audit the home page for what a visitor cannot tell",
         "done_when": "the same thing twice", "day": "2026-10-07", "waits_on": "nothing"}]},
        team, days, 5)
    assert [(w["who"], w["role"], w["day"]) for w in week["work"]] == [
        ("Reese", "seo_specialist", "2026-10-08"), ("Blake", "content_writer", "2026-10-07")]
    assert week["mission"] == "The site says what we do and who it is for."


def test_a_week_is_held_to_its_limit_and_a_mission_needs_work_to_carry_it():
    team = team_of(TEAM, "marketing_director")
    many = {"mission": "m", "work": [{"who": "Blake", "what": f"Write piece number {i} of the week",
                                      "done_when": "it is written out", "waits_on": "nothing"}
                                     for i in range(9)]}
    assert len(validated_week(many, team, ["2026-10-07"], 3)["work"]) == 3
    assert validated_week({"mission": "Be everywhere", "work": []}, team, [], 5) == {
        "mission": "", "work": [], "held": []}
    assert validated_week({"work": many["work"]}, team, [], 5)["work"] == []       # no mission
    assert validated_week(None, team, [], 5) == {"mission": "", "work": [], "held": []}


def test_work_whose_result_cannot_be_used_yet_is_held_not_started():
    """Live: sixty-one drafts unplaced, no channel connected, and the week opened with
    'write three fresh LinkedIn drafts for once a channel is connected'."""
    team = team_of(TEAM, "marketing_director")
    raw = {"mission": "The best of what is written is ready to approve.", "work": [
        {"who": "Blake", "what": "Write three fresh LinkedIn post drafts", "done_when": "three drafts",
         "waits_on": "a_channel"},
        {"who": "Quinn", "what": "Pick the three strongest of the drafts already written",
         "done_when": "the three are named with why", "waits_on": "nothing"},
        {"who": "Reese", "what": "Prepare the plan for after the bundles are approved",
         "done_when": "a plan", "waits_on": "an_open_decision"},
        {"who": "Blake", "what": "Something the director did not say anything about",
         "done_when": "it exists"}]}
    week = validated_week(raw, team, ["2026-10-07"], 5, can_publish=False)
    assert [w["what"] for w in week["work"]] == ["Pick the three strongest of the drafts already written"]
    assert week["held"] == [
        {"who": "Blake", "what": "Write three fresh LinkedIn post drafts",
         "waits_on": "a channel to publish on"},
        {"who": "Reese", "what": "Prepare the plan for after the bundles are approved",
         "waits_on": "a decision that is not Marketing's"},
        {"who": "Blake", "what": "Something the director did not say anything about",
         "waits_on": "a decision that is not Marketing's"}]          # unanswered: the safe reading
    # with a channel connected, work for it is of use
    assert len(validated_week(raw, team, ["2026-10-07"], 5, can_publish=True)["work"]) == 2
    # everything held: no mission is taken on the strength of work that cannot be used
    nothing = validated_week({"mission": "m", "work": raw["work"][:1]}, team, [], 5, can_publish=False)
    assert nothing["mission"] == "" and nothing["work"] == [] and len(nothing["held"]) == 1


def test_last_weeks_mission_is_read_back_part_by_part():
    lines = last_week_lines({"outcome": "The site says who it is for."}, [
        {"title": "Audit the home page", "status": "done"},
        {"title": "Rewrite the headline", "status": "blocked",
         "blocked_reason": "Marketing reported this finished, but the work is not there to open"},
        {"title": "Draft three posts", "status": "pending"}])
    assert lines[0] == "Last week's mission: The site says who it is for. - 1 of 3 part(s) done"
    assert lines[2].startswith("- Rewrite the headline: stuck - Marketing reported this finished")
    assert lines[3] == "- Draft three posts: never started"
    assert last_week_lines(None, []) == []


def test_the_weekly_look_takes_a_mission_and_opens_the_week_with_it(wired):
    last = {"created_at": ago(8), "initiative_id": "init-8"}
    wired["store"].rows[WEEKLY] = last
    wired["before"] = ["Last week's mission: x - 1 of 2 part(s) done"]
    wired["decide"] = {"read": "Nothing can go out yet.", "mission": "The site says who it is for.",
                       "work": [{"who": "Reese", "what": "Audit the home page for clarity",
                                 "done_when": "a list of fixes exists", "day": "2026-10-08",
                                 "waits_on": "nothing"}]}
    assert run() == "weekly"
    # last week is read and closed before deciding, and the director starts from it
    assert wired["closed"] == [last]
    assert wired["decided"][0]["earlier"] == wired["before"]
    assert [t["name"] for t in wired["decided"][0]["team"]] == ["Reese", "Blake", "Quinn"]
    assert wired["decided"][0]["days"][0] == "2026-10-07"
    row = wired["store"].recorded[0]
    assert row["decision"] == "existing" and row["payload"]["mission"] == "The site says who it is for."
    assert wired["opened"][0]["work"][0]["who"] == "Reese"
    signal_id, fields = wired["store"].amended[0]
    assert signal_id == "sig-1"
    assert fields["initiative_id"] == "init-9" and fields["outcome"] == "done"
    assert fields["outcome_note"] is None and fields["payload"]["mission_open_error"] == ""
    assert wired["told"][0]["week"]["mission"] == "The site says who it is for."


def test_a_look_in_the_middle_of_the_week_takes_no_new_mission(wired):
    wired["approvals"] = [bundle("Approve all: Launch (3 posts)", 8)]
    wired["decide"] = {"findings": [{"id": WAITING, "action": "wait", "why": "his to approve"}],
                       "mission": "Start a second week", "work": [
                           {"who": "Blake", "what": "Write something nobody planned for",
                            "done_when": "it exists"}]}
    assert run() == "ignore"
    assert wired["decided"][0]["team"] is None and wired["opened"] == [] and wired["closed"] == []


def test_a_week_that_could_not_be_opened_says_why(wired):
    wired["store"].rows[WEEKLY] = None
    wired["opening"] = {"why": "5 plans are already running, so this week's was not opened."}
    wired["decide"] = {"mission": "m", "work": [{"who": "Blake", "what": "Write the home page copy",
                                                 "done_when": "it is written out",
                                                 "waits_on": "nothing"}]}
    run()
    assert wired["store"].amended[0][1]["outcome"] == "failed"
    assert wired["told"][0]["opened"]["why"].startswith("5 plans are already running")


def test_the_week_becomes_a_plan_whose_steps_name_their_owner_and_what_done_means(monkeypatch):
    from app.repositories import initiative_repository

    made = {}

    class Repo:
        def find_by_name(self, company_id, name):
            return None

        def active(self, company_id, limit=5):
            return made.get("active", [])

        def create(self, company_id, *, name, outcome=None, target_date=None):
            made.update(name=name, outcome=outcome, target_date=target_date)
            return {"id": "init-1"}

        def steps_for(self, ids):
            return {}

        def add_steps(self, initiative_id, company_id, steps):
            made["steps"] = steps
            return len(steps)

    monkeypatch.setattr(initiative_repository, "InitiativeRepository", Repo)
    monkeypatch.setattr(MarketingLoop, "drafts_on_file", staticmethod(
        lambda cid: "WHAT IS ALREADY WRITTEN AND UNPUBLISHED: [1] (linkedin) A draft"))
    week = {"mission": "The site says who it is for.", "work": [
        {"who": "Reese", "role": "seo_specialist", "what": "Audit the home page for clarity",
         "done_when": "a list of fixes exists", "day": "2026-10-08"},
        {"who": "Quinn", "role": "social_media_manager", "what": "Rework the LinkedIn drafts",
         "done_when": "three posts ready", "day": "2026-10-08"}]}
    out = MarketingLoop._open_week(COMPANY, DEPT, week, NOW)
    assert out == {"initiative_id": "init-1", "name": "Marketing - week of 05 Oct", "why": ""}
    assert made["outcome"] == "The site says who it is for." and made["target_date"] == "2026-10-11"
    step = made["steps"][0]
    assert step["owner"] == "Marketing" and step["due_date"] == "2026-10-08"
    assert "Reese's (seo specialist) - hand it to them" in step["brief"]
    assert "Done when: a list of fixes exists" in step["brief"]
    # The drafts go with the work of the people who work from them, and not with a site audit.
    assert "A draft" not in step["brief"]
    assert made["steps"][1]["brief"].endswith("[1] (linkedin) A draft")
    # five plans already running: this week's is not opened on top of them, and says so
    made["active"] = [{"id": i} for i in range(5)]
    assert MarketingLoop._open_week(COMPANY, DEPT, week, NOW)["why"].startswith("5 plans are already running")


def test_a_teammate_is_found_however_the_director_wrote_them_down():
    """Live: asked for a role, the director wrote 'Blake, content_writer' - an exact match
    found nobody and a week of five pieces of work was dropped as 'no work planned'."""
    team = team_of(TEAM + [{"name": "Morgan", "role": "research_analyst"},
                           {"name": "Morgan", "role": "presentation_specialist"}],
                   "marketing_director")
    for who in ("Blake, content_writer", "content_writer", "Content Writer", "blake",
                "Blake (content writer)"):
        assert member_named(who, team)["role"] == "content_writer", who
    assert member_named("Morgan, research_analyst", team)["role"] == "research_analyst"
    assert member_named("Morgan (Research Analyst)", team)["role"] == "research_analyst"
    assert member_named("Morgan", team) is None                  # two people: not a guess
    for nobody in ("growth hacker", "marketing_director", "", None, "Taylor"):
        assert member_named(nobody, team) is None


def test_the_drafts_on_file_go_with_the_work_each_once_and_what_does_not_fit_is_counted():
    """Live: 'refine the sixty-one drafts into five' - and nobody on the team could read
    the drafts. Three specialists said so; nothing was refined."""
    from app.services.departments.marketing import drafts_text
    items = [{"status": "draft", "platform": "linkedin", "body": "Your marketing stack is a mess: " + "x" * 600},
             {"status": "draft", "platform": "linkedin", "body": "Your marketing stack is a mess: " + "x" * 600},
             {"status": "draft", "platform": "instagram", "body": "Launch day! Meet the OS."},
             {"status": "published", "platform": "linkedin", "body": "Already out - not a draft."},
             {"status": "draft", "platform": "linkedin", "body": "   "}]
    text = drafts_text(items)
    assert text.count("Your marketing stack is a mess") == 1            # the same post, once
    assert "[2] (instagram) Launch day! Meet the OS." in text and "Already out" not in text
    assert "the team has no other way to read them" in text
    tight = drafts_text(items, budget=60)
    assert "(1 more exist and did not fit)" in tight
    assert drafts_text([]) == "" and drafts_text([{"status": "draft", "body": ""}]) == ""


def test_a_picture_that_was_never_made_does_not_cost_the_post(monkeypatch):
    """Live: every post carried a picture whose file did not exist, the approval step
    skipped them all for it, and five written posts came to nothing."""
    from app.agents import registry
    from app.repositories import agent_repository
    from app.services.company import initiative_runner

    sent = {}

    class Quinn:
        def _adapt_posts_for_platforms(self, args):
            asset = "gone" if "broken" in args["source_topic"] else "real"
            return {"success": True}, {"social_posts": [
                {"platform": "linkedin", "copy": "A post", "asset_id": asset}]}

        def _submit_campaign_for_approval(self, args):
            sent.update(args)
            return {"success": True}, {}

    monkeypatch.setattr(registry, "agent_for", lambda cid, node: Quinn())
    monkeypatch.setattr(agent_repository.AgentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(agent_repository.AgentRepository, "get_by_department", lambda self, d: [
        {"role": "social_media_manager", "name": "Quinn"}])
    monkeypatch.setattr(initiative_runner.InitiativeRunner, "_approvals_since", staticmethod(
        lambda cid, since: [{"id": "ap", "type": "social_campaign",
                             "payload": {"posts": [{"platform": "linkedin"}]}}]))
    monkeypatch.setattr(MarketingLoop, "_picture_is_there",
                        staticmethod(lambda cid, asset: asset == "real"))
    out = MarketingLoop(loop_mod.DepartmentLoop())._write_week(
        COMPANY, DEPT, MARKETING, {"name": "Taylor"},
        {"posts": [{"channel": "linkedin", "about": "a post with a broken picture"},
                   {"channel": "linkedin", "about": "a post whose picture exists"}]}, FOUND, NOW)
    assert out["status"] == "done" and len(sent["posts"]) == 2
    assert "asset_id" not in sent["posts"][0] and sent["posts"][1]["asset_id"] == "real"


def test_what_could_not_be_sourced_is_shown_as_sentences_whatever_shape_it_came_in():
    from app.services.departments.marketing import claims_in
    assert claims_in([{"platform": "LinkedIn", "claims": ["Trusted by  500 teams", "Trusted by 500 teams"]},
                      "It never makes mistakes", None, {"platform": "x"}]) == [
        "Trusted by 500 teams", "It never makes mistakes"]
    assert claims_in(None) == []


# ── the plan the founder was shown ──────────────────────────────────────────
# What the director makes of the plan is a model's and is checked live. These cover what
# code decides: when the review may run, which week of the plan it is given, that a task
# the founder was shown is not held for want of a channel, and what is recorded and told.

PLAN = {"headline": "A month to the first sign-ups.", "focus": {"goal": "sign-ups"}, "weeks": [
    {"week": 1, "theme": "Foundations", "tasks": [
        {"task": "Write the first founder-led blog post.", "owner": "Blake",
         "role": "Content & copywriting", "department": "Marketing", "needs_approval": True},
        {"task": "Audit the home page for search.", "owner": "Reese",
         "role": "SEO & organic search", "department": "Marketing", "needs_approval": False}]},
    {"week": 2, "theme": "Getting it out", "tasks": [
        {"task": "Schedule three LinkedIn posts.", "owner": "Quinn",
         "role": "Social Media Manager", "department": "Marketing", "needs_approval": True}]}]}
NIGHT = datetime(2026, 10, 7, 23, 10, tzinfo=timezone.utc)      # outside the founder's day
FROM_THE_PLAN = {"read": "The plan's first week is ours to start.", "mission": "Week one is ready to read.",
                 "plan": [{"plan_task": "w1.1", "start": "this_week", "who": "content_writer",
                           "what": "Write the founder-led blog post in full",
                           "done_when": "the whole post is in the reply", "day": "2026-10-09"},
                          {"plan_task": "w1.2", "start": "this_week", "who": "seo_specialist",
                           "what": "Audit the home page for search",
                           "done_when": "a list of fixes exists", "day": "2026-10-10"}],
                 "work": []}


def the_plan(written_at, **over):
    return {"session_id": "plan-thread", "plan": PLAN, "written_at": written_at,
            "pending_since": written_at - timedelta(minutes=4), "failed": False, **over}


def test_nothing_is_planned_while_the_company_is_still_being_set_up(wired):
    wired["store"].rows[WEEKLY] = None
    assert run(company={**COMPANY, "onboarding_completed": False}) == "onboarding"
    assert wired["decided"] == [] and wired["store"].recorded == []
    # once it is set up - or for a row that says nothing either way - it runs as before
    wired["decide"] = {"read": "First look."}
    assert run(company={**COMPANY, "onboarding_completed": True}) == "weekly"


def test_a_plan_on_its_way_is_waited_for_but_only_so_long(wired):
    wired["store"].rows[WEEKLY] = None
    wired["decide"] = {"read": "First look."}
    wired["shown"] = {"session_id": "plan-thread", "pending_since": NOW - timedelta(minutes=3)}
    assert run() == "waiting_for_plan" and wired["decided"] == []
    wired["shown"] = {"session_id": "plan-thread", "pending_since": NOW - timedelta(minutes=50)}
    assert run() == "weekly" and wired["decided"][0]["planned"] is None      # it never came


def test_week_one_is_taken_from_the_plan_the_moment_it_is_written(wired):
    wired["store"].rows[WEEKLY] = None
    wired["shown"] = the_plan(NIGHT - timedelta(minutes=2))
    wired["decide"] = FROM_THE_PLAN
    # ten past eleven at night: the founder finished onboarding minutes ago and is reading it
    assert run(NIGHT) == "weekly"
    planned = wired["decided"][0]["planned"]
    assert planned["week"] == 1 and [t["id"] for t in planned["this_week"]] == ["w1.1", "w1.2"]
    row = wired["store"].recorded[0]
    assert row["payload"]["woke_because"] == "the founder's plan was just written"
    assert row["payload"]["plan"] == {"week": 1, "settled": ["w1.1", "w1.2"]}
    # no channel is connected, and the blog post still goes ahead: it is theirs to read.
    # And whatever day she gave them, a plan written minutes ago starts today.
    started = wired["opened"][0]["work"]
    assert [(w["who"], w["plan_task"], w["day"]) for w in started] == [
        ("Blake", "w1.1", "2026-10-07"), ("Reese", "w1.2", "2026-10-07")]
    assert wired["opened"][0]["held"] == [] and wired["opened"][0]["not_started"] == []
    told = wired["plan_told"][0]
    assert told["planned"]["week"] == 1 and told["who"] == "Taylor"
    assert told["opened"] == {"initiative_id": "init-9", "why": ""}


def test_a_plan_from_yesterday_waits_for_the_founders_morning_like_any_first_review(wired):
    wired["store"].rows[WEEKLY] = None
    wired["shown"] = the_plan(NIGHT - timedelta(hours=20))
    wired["decide"] = FROM_THE_PLAN
    # (with no channel connected the watch still wakes her about that - it takes no mission)
    assert run(NIGHT) != "weekly" and wired["opened"] == [] and wired["plan_told"] == []
    assert all(d["team"] is None and d["planned"] is None for d in wired["decided"])
    morning = NIGHT + timedelta(hours=10)                            # ten past nine
    assert run(morning) == "weekly" and wired["decided"][-1]["planned"]["week"] == 1


def test_a_week_already_taken_is_not_taken_again_because_a_plan_arrived(wired):
    wired["shown"] = the_plan(NOW - timedelta(minutes=2))            # REVIEWED: this week is done
    wired["decide"] = FROM_THE_PLAN
    assert run() != "weekly"
    assert all(d["team"] is None and d["planned"] is None for d in wired["decided"])
    assert wired["plan_told"] == [] and wired["opened"] == []


def test_the_next_monday_takes_the_next_week_of_the_plan_and_what_is_still_owed(wired):
    wired["shown"] = the_plan(NOW - timedelta(days=8))
    wired["store"].rows[WEEKLY] = {"created_at": ago(8), "initiative_id": "init-8", "payload": {
        "mission": "Week one is ready to read.", "work": [{"what": "x"}],
        "plan": {"week": 1, "settled": ["w1.1"]}}}
    wired["decide"] = {"read": "Week two.", "mission": "The audit is done.", "plan": [
        {"plan_task": "w1.2", "start": "this_week", "who": "seo_specialist",
         "what": "Audit the home page for search", "done_when": "a list of fixes exists",
         "day": "2026-10-09"},
        {"plan_task": "w2.1", "start": "cannot_be_made_yet", "who": "social_media_manager",
         "why": "LinkedIn has to be connected by the owner before posts can be scheduled."}]}
    assert run() == "weekly"
    planned = wired["decided"][0]["planned"]
    assert planned["week"] == 2 and planned["just_written"] is False
    assert [t["id"] for t in planned["this_week"]] == ["w2.1"]
    assert [t["id"] for t in planned["earlier"]] == ["w1.2"]
    # a week-old plan keeps the day she gave; what cannot be made yet stays owed, with why
    assert wired["opened"][0]["work"][0]["day"] == "2026-10-09"
    assert wired["opened"][0]["not_started"] == [{"plan_task": "w2.1", "why": (
        "LinkedIn has to be connected by the owner before posts can be scheduled.")}]
    assert wired["store"].recorded[0]["payload"]["plan"] == {"week": 2, "settled": ["w1.2"]}


def test_a_second_look_in_the_same_week_keeps_what_the_first_took_from_the_plan(wired):
    took = {"week": 1, "settled": ["w1.1"]}
    wired["shown"] = the_plan(NOW - timedelta(hours=1, minutes=5))
    wired["store"].rows[WEEKLY] = {"created_at": (NOW - timedelta(hours=1)).isoformat(),
        "outcome": "failed", "initiative_id": "init-9", "payload": {
            "attempt": 1, "mission": "Week one is ready to read.", "work": [{"what": "x"}],
            "plan": took}}
    wired["decide"] = {"read": "Saving the week again."}
    assert run() == "weekly"
    assert wired["decided"][0]["team"] is None and wired["decided"][0]["planned"] is None
    assert wired["store"].recorded[-1]["payload"]["plan"] == took
    assert wired["plan_told"] == []                                  # told once, the first time


def test_the_director_is_shown_the_plan_and_asked_for_it_by_name(monkeypatch):
    """The prompt and context that reach the model - what it makes of them is checked live."""
    from app.repositories import department_signal_repository
    from app.services.departments import founder_plan, mission

    sent = {}
    monkeypatch.setattr(mission, "ask",
                        lambda system, user: sent.update(system=system, user=user) or {})
    monkeypatch.setattr(department_signal_repository, "DepartmentSignalRepository",
                        lambda: type("S", (), {"answers": lambda self, c, d: []})())
    team = team_of(TEAM, "marketing_director")
    planned = founder_plan.for_department(
        "Marketing", the_plan(NOW), [], NOW, NOW - timedelta(days=2))
    loop = MarketingLoop(loop_mod.DepartmentLoop())
    state = read_state([], [], [], [], NOW)
    loop._decide(COMPANY, DEPT, MARKETING, {"name": "Taylor"}, state, [], [], 5, None,
                 team=team, days=["2026-10-07"], planned=planned)
    assert "THE FOUNDER HAS ALREADY BEEN SHOWN A PLAN" in sent["system"]
    assert '"plan": [{"plan_task": "its id", "start": "this_week|cannot_be_made_yet"' in sent["system"]
    assert '"the_plan_the_founder_was_shown"' in sent["user"] and '"id": "w1.1"' in sent["user"]
    assert "the_founder_is_reading_it_now" in sent["user"]
    # with no plan - or on a look that takes no mission - none of it is said
    for kwargs in ({"team": team, "days": ["2026-10-07"]}, {"planned": planned}):
        sent.clear()
        loop._decide(COMPANY, DEPT, MARKETING, {"name": "Taylor"}, state, [], [], 5, None, **kwargs)
        assert "SHOWN A PLAN" not in sent["system"], sent["system"][:200]
        assert '"plan": [{"plan_task"' not in sent["system"]
        assert "the_plan_the_founder_was_shown" not in sent["user"]
