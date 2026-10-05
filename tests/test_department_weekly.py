"""Once a week a department looks at all of itself.

What the director reads into the numbers is a model's and is checked live. These cover what
code decides: when the week opens, what is counted and how, what the forecast may claim, how
many new companies may be found, and that the review is recorded before its work starts.
"""
from datetime import datetime, timedelta, timezone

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


def wire(monkeypatch, decide, prospecting=None):
    from app.repositories import department_signal_repository, lead_repository

    store, told, order = Store(), {}, []
    monkeypatch.setattr(department_signal_repository, "DepartmentSignalRepository", lambda: store)
    monkeypatch.setattr(lead_repository.LeadRepository, "__init__", lambda self: None)
    monkeypatch.setattr(lead_repository.LeadRepository, "list_for_company",
                        lambda self, cid, limit=0: LEADS)
    monkeypatch.setattr(WeeklyReview, "_approvals", staticmethod(lambda cid, dept: APPROVALS))
    monkeypatch.setattr(WeeklyReview, "_decide", lambda self, *a: decide)
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_director",
                        staticmethod(lambda dept, charter: {"name": "Dana", "role": "sales_director"}))

    def prospect(self, company, dept, charter, director, wanted, caps, now):
        order.append(("prospect", len(store.recorded)))
        return prospecting

    monkeypatch.setattr(WeeklyReview, "_prospect", prospect)
    monkeypatch.setattr(WeeklyReview, "_report", staticmethod(
        lambda *a: told.update(decision=a[5], prospecting=a[6])))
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
    assert out == "failed" and order == [] and told == {}
    assert store.recorded[0]["outcome"] == "failed"
    assert store.recorded[0]["payload"]["attempt"] == 1


def test_weekly_work_requires_its_durable_signal(monkeypatch):
    store, told, order = wire(monkeypatch, {"who_we_sell_to": KNOWN,
        "prospect": {"segment": "agencies", "how_many": 5}})
    monkeypatch.setattr(store, "record", lambda row: None)
    outcome = WeeklyReview(loop_mod.DepartmentLoop()).run(
        {"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {}, NOW, "a new week")
    assert outcome == "not_recorded" and not order and not told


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
