"""Once a week a department looks at all of itself.

What the director reads into the numbers is a model's and is checked live. These cover what
code decides: when the week opens, what is counted and how, what the forecast may claim, how
many new companies may be found, and that the review is recorded before its work starts.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.services.departments import loop as loop_mod
from app.services.departments import weekly as mod
from app.services.departments.charters import SALES
from app.services.departments.weekly import (WEEKLY_REVIEW, WeeklyReview, numbers_lines,
                                             validated_weekly, week_numbers, week_opens,
                                             weekly_due)

NOW = datetime(2026, 10, 7, 12, tzinfo=timezone.utc)            # a Wednesday
KNOWN = {"on_file": "marketing agencies with 10 to 50 people", "says": "what_they_are"}


def ago(days):
    return (NOW - timedelta(days=days)).isoformat()


# ── when the week opens ─────────────────────────────────────────────────────

def test_the_week_opens_monday_morning_in_the_companys_own_time():
    assert week_opens(NOW) == datetime(2026, 10, 5, 8, tzinfo=timezone.utc)
    # 08:00 in Kolkata is 02:30 UTC
    assert week_opens(NOW, "Asia/Calcutta") == datetime(2026, 10, 5, 2, 30, tzinfo=timezone.utc)
    # Monday before eight still belongs to last week - no report at midnight
    early = datetime(2026, 10, 5, 6, tzinfo=timezone.utc)
    assert week_opens(early) == datetime(2026, 9, 28, 8, tzinfo=timezone.utc)
    assert week_opens(NOW, "Not/AZone") == week_opens(NOW)


def test_a_department_reviews_itself_once_a_week():
    assert weekly_due(None, NOW) == (True, "first weekly review")
    assert weekly_due({"created_at": ago(6)}, NOW) == (True, "a new week")
    assert weekly_due({"created_at": ago(1)}, NOW)[0] is False


def test_a_review_that_is_due_waits_for_the_founders_day():
    night = datetime(2026, 10, 4, 21, tzinfo=timezone.utc)        # 02:30 Monday in Kolkata
    assert weekly_due(None, night, "Asia/Calcutta") == (False, "waiting for the founder's morning")
    morning = datetime(2026, 10, 5, 3, tzinfo=timezone.utc)       # 08:30 the same Monday
    assert weekly_due(None, morning, "Asia/Calcutta") == (True, "first weekly review")
    late = datetime(2026, 10, 5, 15, tzinfo=timezone.utc)         # 20:30 - tomorrow, then
    assert weekly_due({"created_at": "2026-09-28T03:00:00+00:00"}, late, "Asia/Calcutta")[0] is False
    # an answer from Alex is acted on whatever the hour - someone is awake and just spoke
    last = {"created_at": "2026-10-04T10:00:00+00:00"}
    assert weekly_due(last, night, "Asia/Calcutta", {"recheck_after": night.isoformat()})[0] is True


def test_alexs_answer_to_the_weekly_question_brings_the_review_back():
    last = {"created_at": ago(1)}
    assert weekly_due(last, NOW, None, {"recheck_after": ago(0.5)}) == (
        True, "Alex answered what they raised")
    assert weekly_due(last, NOW, None, {"recheck_after": ago(2)})[0] is False


def test_failed_weekly_work_retries_in_the_day_with_a_limit():
    last = {"created_at": (NOW - timedelta(hours=1)).isoformat(),
            "decision": "existing", "outcome": "failed", "payload": {"attempt": 1}}
    assert weekly_due(last, NOW)[0] is True
    assert weekly_due({**last, "payload": {"attempt": 3}}, NOW)[0] is False
    assert weekly_due({**last, "outcome": "done"}, NOW)[0] is False
    assert weekly_due({**last, "created_at": (NOW - timedelta(minutes=5)).isoformat()}, NOW)[0] is False
    assert weekly_due(last, NOW.replace(hour=23))[0] is False
    # A process that died after reserving the work also gets a bounded retry.
    assert weekly_due({**last, "outcome": None}, NOW)[0] is True
    assert weekly_due({**last, "outcome": None, "decision": "ignore"}, NOW)[0] is False


def test_pending_mission_save_retries_even_when_no_prospecting_was_requested():
    last = {"created_at": (NOW - timedelta(hours=1)).isoformat(),
            "decision": "ignore", "outcome": None,
            "payload": {"attempt": 1, "mission_status": "pending"}}
    assert weekly_due(last, NOW) == (True, "retrying unfinished weekly work")
    assert weekly_due({**last, "outcome": "done"}, NOW)[0] is True
    assert weekly_due({**last, "payload": {**last["payload"], "attempt": 3}}, NOW)[0] is False


def test_a_missing_mission_link_retries_if_only_the_completion_amendment_saved():
    last = {"created_at": (NOW - timedelta(hours=1)).isoformat(),
            "decision": "ignore", "outcome": "done",
            "payload": {"attempt": 1, "mission": "Reach ten.", "work": [{"who": "Sam"}],
                        "mission_status": "opened"}}
    assert weekly_due(last, NOW)[0] is True
    assert weekly_due({**last, "initiative_id": "plan-1"}, NOW)[0] is False


# ── what is counted ─────────────────────────────────────────────────────────

def lead(lid, status, trail, *, captured=20, email="x@y.example", **more):
    return {"id": lid, "company_name": f"Co {lid}", "status": status, "email": email,
            "captured_at": ago(captured), "last_touch_at": ago(trail[-1][1]) if trail else None,
            "stage_changed_at": ago(trail[-1][1]) if trail else None,
            "pipeline": [{"stage": s, "at": ago(d)} for s, d in trail], **more}


LEADS = [
    lead("a", "replied", [("researched", 20), ("contacted", 9), ("replied", 2)]),
    lead("b", "contacted", [("researched", 20), ("contacted", 12)]),            # stalled
    lead("c", "meeting", [("contacted", 15), ("replied", 10), ("meeting", 1)]),
    lead("d", "researched", [("researched", 3)], captured=3, email=None),       # new, no address
    lead("e", "lost", [("contacted", 14), ("lost", 4)]),
    lead("f", "contacted", [("contacted", 2)], do_not_contact=True),
]
APPROVALS = [
    {"type": "outreach_email", "status": "executed", "created_at": ago(9),
     "payload": {"lead_id": "a", "subject": "Quick question"}},
    {"type": "outreach_email", "status": "rejected", "created_at": ago(3), "payload": {"lead_id": "b"}},
    {"type": "outreach_email", "status": "pending", "created_at": ago(1), "payload": {"lead_id": "b"}},
    {"type": "scheduling_offer", "status": "pending", "created_at": ago(1), "payload": {}},
]


def test_the_week_is_counted_off_each_leads_own_trail():
    n = week_numbers(LEADS, APPROVALS, NOW, 5)
    assert n["open"] == 4                                    # not the lost one, not the opt-out
    assert n["at_stage"] == {"researched": 1, "qualified": 0, "contacted": 1, "replied": 1,
                             "meeting": 1, "proposal": 0}
    assert n["this_week"] == {"new": 1, "moved_forward": 3, "replied": 1, "meetings": 1,
                              "won": 0, "lost": 1}
    # which email was answered - the last one sent to that lead before they replied
    assert n["answered"] == [{"company": "Co a", "to": "Quick question"}]
    assert n["emails"] == {"sent": 0, "turned_down": 1, "waiting": 1}
    assert n["now"]["stalled"] == 1 and n["now"]["stalled_names"] == ["Co b"]
    assert n["now"]["no_address"] == 1 and n["now"]["waiting_for_founder"] == 2


def test_arriving_in_the_pipeline_is_new_not_a_move_forward():
    n = week_numbers([lead("d", "researched", [("researched", 3)], captured=3)], [], NOW, 5)
    assert n["this_week"]["new"] == 1 and n["this_week"]["moved_forward"] == 0


def test_actual_contact_does_not_invent_missing_qualification():
    row = lead('inbound', 'contacted', [('contacted', 1)])
    row['pipeline'][0]['qualification_pending'] = True
    n = week_numbers([row], [], NOW, 5)
    assert n['forecast']['contacted_ever'] == 1
    assert n['at_stage']['qualified'] == 0
    row['pipeline'].append({'stage': 'qualified', 'at': NOW.isoformat()})
    assert week_numbers([row], [], NOW, 5)['at_stage']['contacted'] == 1


def test_the_forecast_is_arithmetic_over_the_companys_own_history():
    n = week_numbers(LEADS, APPROVALS, NOW, 5)
    f = n["forecast"]
    # contacted ever: a, b, c, e, f = 5; replied ever: a, c = 2 -> a rate of 0.4
    assert f["contacted_ever"] == 5 and f["replied_ever"] == 2 and f["reply_rate"] == 0.4
    assert f["expected_replies"] == 0.4                       # one open lead sitting at contacted
    # two replies is too little to say how many replies become meetings
    assert f["meeting_rate"] is None and f["expected_meetings"] is None
    line = numbers_lines(n, 5)[-1]
    assert "about 0.4 more replies" in line and "2 of 5 contacted have replied" in line
    assert "In leads, not money" in line and "meetings" not in line


def test_with_too_little_history_the_report_says_so_instead_of_forecasting():
    n = week_numbers(LEADS[:2], [], NOW, 5)
    assert n["forecast"]["reply_rate"] is None
    assert "too little history to forecast from - 2 leads contacted so far" in numbers_lines(n, 5)[-1]


def test_the_lines_say_the_numbers_and_name_what_is_stuck():
    lines = numbers_lines(week_numbers(LEADS, APPROVALS, NOW, 5), 5)
    assert lines[0] == "Pipeline: 4 open leads - 1 researched, 1 contacted, 1 replied, 1 meeting"
    assert lines[1] == ("This week: 1 new, 3 moved forward, 1 replied, 1 meeting booked, "
                        "0 won, 1 lost")
    assert "1 quiet for 5+ days (Co b)" in lines[3]
    assert lines[4] == 'Answered this week: Co a (to "Quick question")'


# ── what code allows of the weekly decision ─────────────────────────────────

def test_new_companies_are_held_to_the_weekly_limit():
    out = validated_weekly({"read": "r", "who_we_sell_to": KNOWN,
                            "prospect": {"segment": " B2B  agencies ",
                                         "how_many": 40, "why": "thin"}}, 15)
    assert out["prospect"] == {"segment": "B2B agencies", "how_many": 15, "why": "thin"}
    used = validated_weekly({"who_we_sell_to": KNOWN,
                             "prospect": {"segment": "agencies", "how_many": 5}}, 0)
    assert used["prospect"] is None and used["limit_reached"] is True


def test_an_audience_described_only_by_our_product_is_not_searched_for():
    """Live: the site says the audience is 'businesses that want AI employees'. Searched for,
    every company found was a competitor selling the same thing."""
    raw = {"read": "Empty.", "prospect": {"segment": "businesses that want AI employees",
                                          "how_many": 10},
           "who_we_sell_to": {"on_file": "Target audience: businesses that want AI employees",
                              "says": "only_that_they_want_what_we_sell"}}
    out = validated_weekly(raw, 15)
    assert out["prospect"] is None and out["needs_buyer"] is True
    assert out["question"].startswith("Who do we go after? All that is on file is: "
                                      '"Target audience: businesses that want AI employees"')
    assert "by what they are" in out["question"]
    # nothing written at all, or the judgement missing: the same - ask, do not search
    for who in ({"on_file": "", "says": "nothing"}, {}, None):
        held = validated_weekly({**raw, "who_we_sell_to": who}, 15)
        assert held["prospect"] is None and "Nothing on file says who buys" in held["question"]
    # the director's own question is kept when they wrote one
    own = validated_weekly({**raw, "question_for_alex": "Agencies or D2C brands?"}, 15)
    assert own["question"] == "Agencies or D2C brands?"


def test_no_segment_means_no_prospecting_and_a_question_is_kept():
    out = validated_weekly({"read": "r", "prospect": {"segment": "", "how_many": 5},
                            "question_for_alex": "Who do we sell to?"}, 15)
    assert out["prospect"] is None and out["question"] == "Who do we sell to?"
    for raw in (None, {}, {"prospect": "agencies"}):
        assert validated_weekly(raw, 15)["prospect"] is None


def test_work_the_weekly_review_started_reads_as_prospects_approached():
    row = {"id": "s", "department": "Sales", "kind": WEEKLY_REVIEW, "created_at": "2026-10-05T03:00",
           "acted_on": ["p1", "p2"], "payload": {"found": [{"id": "p1", "status": "researched"}]}}
    result = loop_mod.results_of(row, {"p1": {"status": "contacted"}, "p2": {"status": "researched"}},
                                 [{"type": "outreach_email", "status": "approved",
                                   "created_at": "2026-10-05T04:00", "payload": {"lead_id": "p1"}}])
    line = loop_mod.results_line(result)
    assert line.startswith("Sales approached 2 new prospects on 2026-10-05: first emails 1 approved")


# ── the review itself ───────────────────────────────────────────────────────

class Store:
    def __init__(self, last=None):
        self.last, self.recorded, self.amended = last, [], []

    def latest(self, company_id, department, kind, **kwargs):
        return self.last if kind == WEEKLY_REVIEW else {"subject_ids": [],
                                                       "created_at": NOW.isoformat()}

    def answered(self, *a, **k):
        return None

    def record(self, row):
        self.recorded.append(row)
        return {**row, "id": f"sig-{len(self.recorded)}"}

    def amend(self, signal_id, company_id, fields):
        self.amended.append((signal_id, fields))

    def recent_work(self, *a, **k):
        return []


SALES_TEAM = [
    {"name": "Dana", "role": "sales_director"},
    {"name": "Jordan", "role": "sales_development_rep",
     "system_prompt": "You are Jordan, the Sales Development Rep. You find who to talk to."},
    {"name": "Sam", "role": "sales_analyst",
     "system_prompt": "You are Sam, the Sales Analyst. You read the pipeline's numbers."},
    {"name": "Morgan", "role": "account_executive",
     "system_prompt": "You are Morgan, the Account Executive. You run the deal once they answer."}]


def wire(monkeypatch, decide, prospecting=None):
    from app.repositories import agent_repository, department_signal_repository, lead_repository
    from app.services.departments import mission

    store, told, order = Store(), {}, []
    # The team is read from what is installed.
    monkeypatch.setattr(agent_repository.AgentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(agent_repository.AgentRepository, "get_by_department",
                        lambda self, d: SALES_TEAM)
    monkeypatch.setattr(mission, "close_last_week", lambda company_id, last: (
        told.setdefault("closed", []).append((last or {}).get("initiative_id"))
        or (["Last week's mission: reach ten - 1 of 2 part(s) done"]
            if (last or {}).get("initiative_id") else [])))

    def open_week(company, dept, week, now, *, on_file=""):
        told["opened"] = {"week": week, "on_file": on_file}
        return {"initiative_id": "plan-1", "name": "Sales - week of 05 Oct", "why": ""}

    monkeypatch.setattr(mission, "open_week", open_week)
    monkeypatch.setattr(department_signal_repository, "DepartmentSignalRepository", lambda: store)
    monkeypatch.setattr(lead_repository.LeadRepository, "__init__", lambda self: None)
    monkeypatch.setattr(lead_repository.LeadRepository, "list_for_company",
                        lambda self, cid, limit=0: LEADS)
    monkeypatch.setattr(WeeklyReview, "_approvals", staticmethod(lambda cid, dept: APPROVALS))
    monkeypatch.setattr(WeeklyReview, "_decide",
                        lambda self, *a, **k: told.update(asked=k, earlier=a[5]) or decide)
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_director",
                        staticmethod(lambda dept, charter: {"name": "Dana", "role": "sales_director"}))

    def prospect(self, company, dept, charter, director, wanted, caps, now):
        order.append(("prospect", len(store.recorded)))
        return prospecting

    monkeypatch.setattr(WeeklyReview, "_prospect", prospect)
    monkeypatch.setattr(WeeklyReview, "_report", staticmethod(
        lambda *a, **k: told.update(decision=a[5], prospecting=a[6], reported=k)))
    return store, told, order


def run(monkeypatch, decide, prospecting=None):
    store, told, order = wire(monkeypatch, decide, prospecting)
    out = WeeklyReview(loop_mod.DepartmentLoop()).run(
        {"id": "co", "name": "Zavorik"}, {"id": "d", "name": "Sales"}, SALES,
        {"department_autonomy": {"max_new_prospects_per_week": 15}}, NOW, "a new week")
    return out, store, told, order


def test_a_week_that_needs_no_prospects_is_recorded_and_reported(monkeypatch):
    out, store, told, order = run(monkeypatch, {"read": "Two replies came in.", "prospect": None})
    assert out == "weekly" and order == []
    row = store.recorded[0]
    assert row["kind"] == WEEKLY_REVIEW and row["decision"] == "ignore"
    assert row["outcome"] == "done"
    assert row["reason"] == "Two replies came in." and row["payload"]["numbers"]["open"] == 4
    # next due when next week opens
    assert row["recheck_after"] == datetime(2026, 10, 12, 8, tzinfo=timezone.utc).isoformat()
    assert told["prospecting"] is None


def test_empty_director_response_is_failure_not_a_completed_week(monkeypatch):
    out, store, told, order = run(monkeypatch, {})
    assert out == "failed" and order == []
    assert "decision" not in told and "opened" not in told      # nothing reported or started
    assert store.recorded[0]["outcome"] == "failed"
    assert store.recorded[0]["payload"]["attempt"] == 1


def test_weekly_work_requires_its_durable_signal(monkeypatch):
    store, told, order = wire(monkeypatch, {"who_we_sell_to": KNOWN,
        "prospect": {"segment": "agencies", "how_many": 5}})
    monkeypatch.setattr(store, "record", lambda row: None)
    outcome = WeeklyReview(loop_mod.DepartmentLoop()).run(
        {"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {}, NOW, "a new week")
    assert outcome == "not_recorded" and not order
    assert "decision" not in told and "opened" not in told


def test_weekly_retry_preserves_its_attempt_budget(monkeypatch):
    store, told, order = wire(monkeypatch, {"read": "Retrying the search.",
        "who_we_sell_to": KNOWN, "prospect": {"segment": "agencies", "how_many": 5}},
        {"segment": "agencies", "error": "model unavailable"})
    store.last = {"created_at": (NOW - timedelta(hours=1)).isoformat(),
                  "outcome": "failed", "payload": {"attempt": 2}}
    WeeklyReview(loop_mod.DepartmentLoop()).run(
        {"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {}, NOW,
        "retrying unfinished weekly work")
    assert store.recorded[0]["payload"]["attempt"] == 3
    assert store.amended[0][1]["payload"]["attempt"] == 3
    assert store.amended[0][1]["outcome"] == "failed"


def test_the_review_is_recorded_before_the_search_starts(monkeypatch):
    found = [{"id": "p1", "company": "Acme"}]
    out, store, told, order = run(
        monkeypatch, {"read": "Thin.", "who_we_sell_to": KNOWN,
                      "prospect": {"segment": "agencies", "how_many": 8}},
        {"segment": "agencies", "listed": 6, "new": 4, "already_known": 2, "approached": ["p1"],
         "found": found, "play": {"status": "done", "why": None}})
    assert order == [("prospect", 1)]          # one row already written when the search began
    assert store.recorded[0]["decision"] == "existing" and store.recorded[0]["acted_on"] == []
    signal_id, fields = store.amended[0]
    assert signal_id == "sig-1" and fields["acted_on"] == ["p1"] and fields["outcome"] == "done"
    assert fields["payload"]["found"] == found          # what results are measured against
    assert fields["payload"]["prospecting"]["new"] == 4


def test_a_question_for_alex_is_a_request_of_its_own(monkeypatch):
    out, store, told, order = run(
        monkeypatch, {"read": "Empty pipeline.", "prospect": None,
                      "question_for_alex": "Nothing says who buys from us - who do we go after?"})
    main, request = store.recorded
    assert main["decision"] == "ignore"
    assert request["decision"] == "escalate" and request["kind"] == WEEKLY_REVIEW
    assert request["reason"].startswith("Nothing says who buys") and request["payload"]["beside"]


def test_a_search_that_breaks_is_reported_not_repeated(monkeypatch):
    store, told, order = wire(monkeypatch, {"who_we_sell_to": KNOWN,
                                            "prospect": {"segment": "agencies", "how_many": 5}})
    monkeypatch.setattr(WeeklyReview, "_prospect",
                        lambda self, *a: (_ for _ in ()).throw(RuntimeError("search down")))
    WeeklyReview(loop_mod.DepartmentLoop()).run(
        {"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {}, NOW, "a new week")
    assert store.amended[0][1]["outcome"] == "failed"
    assert "search down" in told["prospecting"]["error"]


def test_when_the_week_has_opened_the_loop_reviews_instead_of_watching(monkeypatch):
    from app.repositories import department_signal_repository

    store = Store(last=None)                               # never reviewed
    monkeypatch.setattr(department_signal_repository, "DepartmentSignalRepository", lambda: store)
    ran = []
    monkeypatch.setattr(WeeklyReview, "run", lambda self, *a: ran.append(a[4:6]) or "weekly")
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_department",
                        lambda self, *a: ran.append("watch") or "quiet")
    loop = loop_mod.DepartmentLoop()
    assert loop._weekly_or_watch({"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {}, NOW) == "weekly"
    assert ran == [(NOW, "first weekly review")]
    store.last = {"created_at": ago(1)}                    # reviewed this week
    assert loop._weekly_or_watch({"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {}, NOW) == "quiet"
    assert ran[-1] == "watch"


# ── finding and approaching new companies ───────────────────────────────────

def test_only_companies_the_director_chose_are_looked_up_and_written_to(monkeypatch):
    from app.agents import registry
    from app.repositories import agent_repository, lead_repository

    pipeline = [{"id": "old", "company_name": "Old Co", "status": "contacted", "captured_at": ago(30)}]
    calls = {"contacts": []}

    class Jordan:
        def _build_lead_list(self, args):
            calls["list"] = args
            pipeline.extend([
                {"id": "p1", "company_name": "Acme", "target_domain": "acme.example",
                 "status": "researched", "captured_at": ago(0), "notes": "raised a round"},
                {"id": "p2", "company_name": "Beta", "target_domain": "beta.example",
                 "status": "researched", "captured_at": ago(0), "notes": "a directory listing"}])
            return {"success": True, "lead_count": 3, "already_known": 1}, {}

        def _find_contacts(self, args):
            calls["contacts"].append(args["company"])
            next(l for l in pipeline if l["company_name"] == args["company"])["email"] = "jo@acme.example"
            return {}, {}

    monkeypatch.setattr(registry, "agent_for", lambda cid, node: Jordan())
    monkeypatch.setattr(agent_repository.AgentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(agent_repository.AgentRepository, "get_by_department", lambda self, d: [
        {"role": "sales_development_rep", "name": "Jordan"}])
    monkeypatch.setattr(lead_repository.LeadRepository, "__init__", lambda self: None)
    monkeypatch.setattr(lead_repository.LeadRepository, "list_for_company",
                        lambda self, cid, limit=0: list(pipeline))
    def update_work(self, lead_id, company_id, fields):
        row = next(l for l in pipeline if l["id"] == lead_id)
        row.update(fields)
        return row
    monkeypatch.setattr(lead_repository.LeadRepository, "update", update_work)
    monkeypatch.setattr(WeeklyReview, "_choose", lambda self, company, charter, director, facts, n: (
        ["p1"], [{"id": "p2", "why": "fit not shown"}]))
    played = {}

    def play(self, company, dept, charter, found, chosen, why_now, ask, *, email):
        played.update(found=found, chosen=chosen, ask=ask, email=email)
        return {"status": "done", "why": None}

    monkeypatch.setattr(loop_mod.DepartmentLoop, "_play", play)
    out = WeeklyReview(loop_mod.DepartmentLoop())._prospect(
        {"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {"name": "Dana"},
        {"segment": "B2B agencies", "how_many": 10, "why": "thin pipeline"},
        {"max_leads_per_recovery": 10}, NOW)
    assert calls["list"] == {"segment": "B2B agencies", "count": 10}
    assert calls["contacts"] == ["Acme"]                  # nobody looked up for the one left
    assert out["new"] == 2 and out["already_known"] == 1 and out["approached"] == ["p1"]
    assert out["left"] == [{"id": "p2", "company": "Beta", "why": "fit not shown"}]
    assert pipeline[2]["qualification"]["sales_work"]["owner"] == "sales_director"
    assert pipeline[2]["qualification"]["sales_work"]["reason"] == "fit not shown"
    assert played["chosen"] == ["p1"] and played["email"] == "first email"
    assert played["ask"] == loop_mod.DepartmentLoop.FIRST_EMAIL
    assert played["found"][0]["email"] == "jo@acme.example"      # read again after the lookup


def test_a_search_that_finds_nothing_new_approaches_nobody(monkeypatch):
    from app.agents import registry
    from app.repositories import agent_repository, lead_repository

    class Jordan:
        def _build_lead_list(self, args):
            return {"success": False, "error": "Live research returned nothing"}, {}

    monkeypatch.setattr(registry, "agent_for", lambda cid, node: Jordan())
    monkeypatch.setattr(agent_repository.AgentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(agent_repository.AgentRepository, "get_by_department", lambda self, d: [
        {"role": "sales_development_rep", "name": "Jordan"}])
    monkeypatch.setattr(lead_repository.LeadRepository, "__init__", lambda self: None)
    monkeypatch.setattr(lead_repository.LeadRepository, "list_for_company", lambda self, cid, limit=0: [])
    out = WeeklyReview(loop_mod.DepartmentLoop())._prospect(
        {"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {"name": "Dana"},
        {"segment": "x", "how_many": 5, "why": ""}, {"max_leads_per_recovery": 10}, NOW)
    assert out["new"] == 0 and out["error"] == "Live research returned nothing"
    assert "play" not in out


def test_with_no_address_published_the_general_inbox_on_their_own_domain_is_used():
    lead = {"id": "p1", "company_name": "Acme", "notes": "raised a round", "email": None}
    updates = []

    class Repo:
        def list_for_company(self, cid, limit=0):
            return [lead]

        def update(self, lead_id, cid, patch):
            updates.append(patch)
            return patch

    looked = {"company_addresses": [
        ["Acme", "press@some-agency.example", "https://acme.example/contact"],   # not theirs
        ["Acme", "hello@acme.example", "https://acme.example/contact"]]}
    facts = {"company": "Acme", "domain": "acme.example"}
    assert WeeklyReview._use_general_inbox(Repo(), "co", "p1", facts, looked) is True
    assert updates[0]["email"] == "hello@acme.example" and updates[0]["email_verified"] is None
    assert "general inbox, printed on their own site (https://acme.example/contact)" in updates[0]["notes"]
    assert "not a named person's" in updates[0]["notes"]
    # a lead that already has an address is left alone; so is one with nothing on its domain
    lead["email"] = "jo@acme.example"
    assert WeeklyReview._use_general_inbox(Repo(), "co", "p1", facts, looked) is False
    lead["email"] = None
    assert WeeklyReview._use_general_inbox(Repo(), "co", "p1", facts, {"company_addresses": [
        ["Acme", "press@some-agency.example", ""]]}) is False


# ── the week's mission ──────────────────────────────────────────────────────

def work(who, what, *, waits="nothing", day="2026-10-08", done="A page the founder can read.",
         near="none", output=""):
    return {"who": who, "this_week": "work", "what": what, "done_when": done,
            "waits_on": waits, "nearest_standing_job": near, "its_output": output, "day": day}


WEEK = {"read": "Nine accounts have no address.", "prospect": None,
        "work": [work("sales_analyst", "Say what the nine accounts with no address have in common"),
                 work("Jordan", "Name the buyer's title at each of the nine accounts"),
                 {"who": "account_executive", "this_week": "nothing", "what": "", "done_when": ""}],
        "mission": "By Sunday the founder knows which of the nine accounts are worth an address."}


def test_the_director_is_asked_for_a_week_and_it_becomes_the_plan(monkeypatch):
    """Sales had standing work and no week: the director was woken about one thing at a
    time and nobody on the team had anything of their own to do between alarms."""
    out, store, told, order = run(monkeypatch, WEEK)
    assert out == "weekly"
    # she is shown her team (not herself) and the days left, to plan from
    assert [t["name"] for t in told["asked"]["team"]] == ["Jordan", "Sam", "Morgan"]
    assert told["asked"]["team"][1]["owns"] == "You read the pipeline's numbers."
    # each beside the standing work already theirs - with delivery off, the researcher's is
    # this Monday's search and the lookup for what it chose
    assert told["asked"]["team"][0]["standing_work_already_theirs"] == [
        "finding_companies", "contact_lookup"]
    assert dict(told["asked"]["standing"])["monday_count"].startswith("Sam's, without being asked")
    assert told["asked"]["days"] == ["2026-10-07", "2026-10-08", "2026-10-09", "2026-10-10",
                                     "2026-10-11"]
    # the mission and its parts are on the record, and opened as this week's plan
    row = store.recorded[0]
    assert row["payload"]["mission"].startswith("By Sunday the founder knows")
    assert [(w["who"], w["day"]) for w in row["payload"]["work"]] == [
        ("Sam", "2026-10-08"), ("Jordan", "2026-10-08")]
    assert told["opened"]["week"]["work"] == row["payload"]["work"]
    assert ("sig-1", {"initiative_id": "plan-1"}) in store.amended
    # and the founder is told
    assert told["reported"]["week"]["mission"] == row["payload"]["mission"]
    assert told["reported"]["opened"]["initiative_id"] == "plan-1"


def test_the_pipeline_goes_with_every_part_of_the_week(monkeypatch):
    """The week's work is to learn from the pipeline's rows, and not every role has a tool
    that reads them."""
    out, store, told, order = run(monkeypatch, WEEK)
    on_file = told["opened"]["on_file"]
    assert on_file.startswith("THE PIPELINE AS IT STANDS")
    assert all(f"Co {lid}" in on_file for lid in ("a", "b", "c"))


def test_a_second_look_in_the_same_week_does_not_take_a_second_mission(monkeypatch):
    """Alex answers on Tuesday and the review runs again. Asked for the week a second time,
    the director opens a second set of work for the same people."""
    store, told, order = wire(monkeypatch, WEEK)
    store.last = {"created_at": ago(1), "initiative_id": "plan-1", "outcome": "done",
                  "payload": {"attempt": 1, "mission": "Reach ten.",
                              "work": [{"who": "Sam", "what": "Count them"}]}}
    WeeklyReview(loop_mod.DepartmentLoop()).run(
        {"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {}, NOW,
        "Alex answered what they raised")
    assert told["asked"]["team"] is None                 # not asked for the week again
    assert "opened" not in told and "closed" not in told  # this week's plan is left alone
    row = store.recorded[0]
    assert row["payload"]["mission"] == "Reach ten."      # carried, so a third look sees it
    assert ("sig-1", {"initiative_id": "plan-1"}) in store.amended
    assert told["reported"]["week"] is None               # and not announced a second time


def test_a_week_with_no_mission_yet_may_take_one_on_a_second_look(monkeypatch):
    """Monday's look found nothing worth a day because nobody had said who buys. Alex
    answers; the same week can still be given its work."""
    store, told, order = wire(monkeypatch, WEEK)
    store.last = {"created_at": ago(1), "outcome": "done", "payload": {"attempt": 1, "mission": ""}}
    WeeklyReview(loop_mod.DepartmentLoop()).run(
        {"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {}, NOW,
        "Alex answered what they raised")
    assert told["asked"]["team"] and told["opened"]["week"]["work"]
    assert "closed" not in told                           # nothing of an earlier week to close


def test_last_weeks_plan_is_read_and_closed_when_a_new_week_opens(monkeypatch):
    store, told, order = wire(monkeypatch, WEEK)
    store.last = {"created_at": ago(7), "initiative_id": "plan-0", "outcome": "done",
                  "payload": {"mission": "Reach ten."}}
    WeeklyReview(loop_mod.DepartmentLoop()).run(
        {"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {}, NOW, "a new week")
    assert told["closed"] == ["plan-0"]
    # what it led to is what the director starts from, and what the founder reads first
    assert told["earlier"][-1].startswith("Last week's mission: reach ten")
    assert told["reported"]["before"][0].startswith("Last week's mission")


def test_the_mission_survives_the_search_that_follows_it(monkeypatch):
    """The row is rewritten when prospecting ends. Rewritten without the mission, next
    Monday could not find last week's plan and a second look would take a second one."""
    out, store, told, order = run(
        monkeypatch, {**WEEK, "who_we_sell_to": KNOWN,
                      "prospect": {"segment": "agencies", "how_many": 5}},
        {"segment": "agencies", "listed": 3, "new": 2, "already_known": 1, "approached": [],
         "found": [], "play": {"status": "done", "why": None}})
    after_search = [f for _, f in store.amended if "payload" in f][0]
    assert after_search["payload"]["mission"] == WEEK["mission"]
    assert len(after_search["payload"]["work"]) == 2
    assert order == [("prospect", 1)] and "opened" in told   # the plan was opened first


@pytest.mark.parametrize("opening", [
    {"why": "Plan could not be saved."},
    {"initiative_id": "plan-1", "why": "Its steps could not be recorded."},
    None,
    RuntimeError("database down"),
])
def test_failed_or_partial_mission_opening_is_durable_and_retryable(monkeypatch, opening):
    from app.services.departments import mission

    store, told, order = wire(monkeypatch, WEEK)

    def open_week(*a, **k):
        # If the worker dies here, the durable reservation still asks for a retry.
        assert store.recorded[0]["outcome"] is None
        assert store.recorded[0]["payload"]["mission_status"] == "pending"
        if isinstance(opening, Exception):
            raise opening
        return opening

    monkeypatch.setattr(mission, "open_week", open_week)
    WeeklyReview(loop_mod.DepartmentLoop()).run(
        {"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {}, NOW, "a new week")
    final = {**store.recorded[0], **store.amended[-1][1], "created_at": NOW.isoformat()}
    assert final["outcome"] == "failed"
    assert final["payload"]["mission_status"] == "failed"
    assert final["payload"]["mission"] == WEEK["mission"]
    assert final["payload"]["work"]
    assert weekly_due(final, NOW + timedelta(minutes=31))[0] is True
    assert weekly_due(final, NOW + timedelta(minutes=5))[0] is False
    assert not order


@pytest.mark.parametrize("initiative_id", [None, "plan-1"])
def test_saving_a_carried_mission_reuses_work_without_model_or_prospecting(monkeypatch, initiative_id):
    store, told, order = wire(monkeypatch, WEEK)
    saved_work = [{"who": "Sam", "role": "sales_analyst", "what": "Count the dropped accounts",
                   "done_when": "A written account of why they were dropped.", "day": "2026-10-08"}]
    store.last = {"created_at": (NOW - timedelta(hours=1)).isoformat(), "outcome": "failed",
                  "initiative_id": initiative_id,
                  "payload": {"attempt": 1, "mission": WEEK["mission"], "work": saved_work,
                              "mission_status": "failed", "mission_error": "Steps did not save",
                              "prospecting_outcome": "done",
                              "raw_decision": {**WEEK, "who_we_sell_to": KNOWN,
                                               "prospect": {"segment": "agencies", "how_many": 5}}}}

    def no_model(*a, **k):
        raise AssertionError("Saving the chosen mission does not require another director call")

    monkeypatch.setattr(WeeklyReview, "_decide", no_model)
    WeeklyReview(loop_mod.DepartmentLoop()).run(
        {"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {}, NOW,
        "retrying unfinished weekly work")
    assert told["opened"]["week"]["work"] == saved_work
    assert told["opened"]["on_file"].startswith("THE PIPELINE AS IT STANDS")
    assert store.recorded[0]["payload"]["attempt"] == 2
    assert store.amended[-1][1]["outcome"] == "done"
    assert store.amended[-1][1]["payload"]["mission_status"] == "opened"
    assert store.amended[-1][1]["payload"]["mission_error"] == ""
    assert not order


def test_empty_director_response_preserves_the_same_weeks_mission_and_link(monkeypatch):
    store, told, order = wire(monkeypatch, {})
    carried = {"attempt": 1, "mission": "Reach ten.", "work": [{"who": "Sam", "what": "Count them"}],
               "mission_status": "opened", "prospecting_outcome": "done"}
    store.last = {"created_at": ago(1), "initiative_id": "plan-1", "outcome": "done",
                  "payload": carried}
    outcome = WeeklyReview(loop_mod.DepartmentLoop()).run(
        {"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {}, NOW,
        "Alex answered what they raised")
    assert outcome == "failed"
    row = store.recorded[0]
    assert row["initiative_id"] == "plan-1"
    assert row["payload"]["mission"] == carried["mission"]
    assert row["payload"]["work"] == carried["work"]
    assert row["payload"]["mission_status"] == "opened"
    assert row["payload"]["attempt"] == 2
    assert "opened" not in told and not order


def test_successful_prospecting_does_not_hide_or_repeat_a_failed_mission_save(monkeypatch):
    from app.services.departments import mission

    store, told, order = wire(monkeypatch, {**WEEK, "who_we_sell_to": KNOWN,
        "prospect": {"segment": "agencies", "how_many": 5}},
        {"segment": "agencies", "listed": 2, "new": 2, "approached": ["p1"],
         "found": [{"id": "p1", "company": "Acme"}], "play": {"status": "done"}})
    monkeypatch.setattr(mission, "open_week", lambda *a, **k: {
        "initiative_id": "plan-1", "why": "Its steps could not be recorded."})
    review = WeeklyReview(loop_mod.DepartmentLoop())
    company, dept = {"id": "co"}, {"id": "d", "name": "Sales"}
    review.run(company, dept, SALES, {}, NOW, "a new week")
    final = {**store.recorded[0], "created_at": NOW.isoformat()}
    for _, fields in store.amended:
        final.update(fields)
    assert final["outcome"] == "failed"
    assert final["payload"]["mission_status"] == "failed"
    assert final["payload"]["prospecting_outcome"] == "done"
    assert final["acted_on"] == ["p1"]
    store.last = final
    monkeypatch.setattr(mission, "open_week", lambda *a, **k: {"initiative_id": "plan-1", "why": ""})
    review.run(company, dept, SALES, {}, NOW + timedelta(minutes=31),
               "retrying unfinished weekly work")
    assert order == [("prospect", 1)]
    assert store.recorded[-1]["acted_on"] == ["p1"]
    assert store.amended[-1][1]["outcome"] == "done"
    assert store.amended[-1][1]["payload"]["found"] == [{"id": "p1", "company": "Acme"}]


@pytest.mark.parametrize("needs_prospects", [False, True])
def test_worker_death_during_mission_opening_can_resume_the_reserved_mission(monkeypatch, needs_prospects):
    from app.services.departments import mission

    class WorkerStopped(BaseException):
        pass

    decision = {**WEEK, **({"who_we_sell_to": KNOWN,
                           "prospect": {"segment": "agencies", "how_many": 5}}
                          if needs_prospects else {})}
    store, told, order = wire(monkeypatch, decision, {
        "segment": "agencies", "approached": [], "found": [], "play": {"status": "done"}})

    def interrupted(*a, **k):
        raise WorkerStopped()

    monkeypatch.setattr(mission, "open_week", interrupted)
    review = WeeklyReview(loop_mod.DepartmentLoop())
    company, dept = {"id": "co"}, {"id": "d", "name": "Sales"}
    with pytest.raises(WorkerStopped):
        review.run(company, dept, SALES, {}, NOW, "a new week")
    store.last = {**store.recorded[0], "created_at": NOW.isoformat()}
    assert store.last["payload"]["mission_status"] == "pending"
    assert weekly_due(store.last, NOW + timedelta(minutes=31))[0] is True
    monkeypatch.setattr(mission, "open_week", lambda *a, **k: {"initiative_id": "plan-1", "why": ""})

    def no_model(*a, **k):
        raise AssertionError("A reserved mission resumes from its saved director decision")

    monkeypatch.setattr(WeeklyReview, "_decide", no_model)
    review.run(company, dept, SALES, {}, NOW + timedelta(minutes=31),
               "retrying unfinished weekly work")
    assert store.amended[-1][1]["outcome"] == "done"
    assert store.amended[-1][1]["payload"]["mission"] == WEEK["mission"]
    assert order == ([("prospect", 2)] if needs_prospects else [])


def test_work_that_prepares_for_an_answer_waits_until_a_lead_has_answered():
    """A discovery guide for a meeting nobody has booked is the pile a post for a channel
    nobody connected is."""
    from app.services.departments import mission, sales_week

    team = mission.team_of(SALES_TEAM, "sales_director")
    days = ["2026-10-08"]
    raw = {"mission": "Ready for the first call.",
           "work": [work("account_executive", "Write the questions for a first discovery call",
                         waits="a_conversation"),
                    work("sales_analyst", "Say why two leads were dropped")]}
    nobody = {"at_stage": {"researched": 9, "contacted": 1, "replied": 0, "meeting": 0}}
    quiet = sales_week.validated(raw, team, days, 5, nobody)
    assert [w["who"] for w in quiet["work"]] == ["Sam"]
    assert quiet["held"] == [{"who": "Morgan", "waits_on": "a lead who has answered",
                              "what": "Write the questions for a first discovery call"}]
    someone = {"at_stage": {"contacted": 3, "replied": 1}}
    assert [w["who"] for w in sales_week.validated(raw, team, days, 5, someone)["work"]] == [
        "Morgan", "Sam"]
    # an answer that is not one of Sales' own is read as waiting - the safe reading
    odd = {"mission": "x" * 20, "work": [work("sales_analyst", "Say why two leads were dropped",
                                               waits="a_channel")]}
    assert sales_week.validated(odd, team, days, 5, someone)["work"] == []


def test_the_pipeline_on_file_says_why_a_lead_was_dropped_and_counts_what_did_not_fit():
    from app.services.departments.sales_week import pipeline_on_file

    dropped = lead("z", "disqualified", [("researched", 6), ("disqualified", 3)])
    dropped["pipeline"][-1].update(by="sales_review", note="A band, not a software company.")
    bare = lead("y", "researched", [("researched", 2)], email=None)
    text = pipeline_on_file([dropped, bare], NOW)
    assert "Co y - researched, quiet 2 day(s), no address on file" in text
    assert "Co z - disqualified" in text and "last step by sales review: A band, not a software" in text
    assert text.index("Co y") < text.index("Co z")              # the most recent first
    short = pipeline_on_file([dropped, bare], NOW, budget=120)
    assert "(1 more exist and did not fit)" in short
    assert pipeline_on_file([], NOW) == ""


def test_an_item_that_makes_what_a_standing_job_makes_anyway_is_not_handed_out():
    """With the search already in `prospect`, the researcher was given "build a lead list of
    3 new B2B SaaS companies" as his week - the same search twice. Asked only which job
    "already does" an item, the director answered with the nearest one instead, and work
    no job does - finding out why the lookup failed - was dropped as the lookup's."""
    from app.services.departments import mission, sales_week

    team = mission.team_of(SALES_TEAM, "sales_director")
    raw = {"mission": "Know why nine accounts have no address.", "work": [
        work("Jordan", "Build a lead list of 3 new B2B SaaS companies",
             near="finding_companies", output="same_as_that_job"),
        work("Jordan", "Find out why the lookup found no address at nine accounts",
             near="contact_lookup", output="something_that_job_never_makes"),
        work("Sam", "Say which stages the pipeline is at", near="monday_count"),     # no answer
        work("Sam", "Count what moved since Friday", near="a_job_nobody_runs",
             output="something_that_job_never_makes"),
        work("Morgan", "Say which two accounts are worth a call first")]}
    week = sales_week.validated(raw, team, ["2026-10-08"], 5,
                                {"at_stage": {"replied": 1}})
    assert [(w["who"], w["what"]) for w in week["work"]] == [
        ("Jordan", "Find out why the lookup found no address at nine accounts"),
        ("Morgan", "Say which two accounts are worth a call first")]
    assert [(a["who"], a["by"]) for a in week["already"]] == [
        ("Jordan", "finding companies"), ("Sam", "monday count"), ("Sam", "")]
    text = "\n".join(mission.week_lines(week, {"initiative_id": "p", "why": ""}, "Dana"))
    assert "*Not handed out* - it already runs without anyone asking:" in text
    assert "- Jordan: Build a lead list of 3 new B2B SaaS companies _(done by: finding companies)_" in text


def test_the_standing_work_is_what_this_workspace_actually_runs_and_whose_it_is():
    from app.services.departments import mission, sales_week

    team = mission.team_of(SALES_TEAM, "sales_director")
    on = dict(sales_week.standing_work(True, 5, SALES, team))
    off = dict(sales_week.standing_work(False, 5, SALES, team))
    assert list(on) == list(off) == ["finding_companies", "contact_lookup", "first_emails",
                                     "follow_ups", "replies", "meetings", "monday_count"]
    assert on["finding_companies"].startswith("Jordan's, without being asked - the search you "
                                              "ask for in `prospect`")
    # the daily refill and the retried lookup run only with direct delivery on
    assert "any other day the pipeline runs short" in on["finding_companies"]
    assert "any other day" not in off["finding_companies"]
    assert "looked up again on the day it was booked for" in on["contact_lookup"]
    assert "chosen from that search" in off["contact_lookup"]
    assert "waits for the founder's yes" in off["first_emails"]
    assert on["meetings"].startswith("Morgan's") and on["follow_ups"].startswith("a lead quiet")
    shown = {t["name"]: t.get("standing_work_already_theirs")
             for t in sales_week.with_standing(team, SALES, True)}
    assert shown == {"Jordan": ["finding_companies", "contact_lookup"],
                     "Sam": ["monday_count"], "Morgan": ["meetings"]}
    brief = sales_week.brief(4, sales_week.standing_work(True, 5, SALES, team))
    assert "- finding_companies: Jordan's, without being asked" in brief
    assert '"nearest_standing_job": "finding_companies|contact_lookup|' in sales_week.fields()
