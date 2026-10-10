"""A department notices, decides, remembers - within limits code sets.

What the director decides is a model's judgement and is checked live. These cover what code
decides around it: what counts as stalled, when the director is woken at all, which parts of
a decision are followed, and what happens when the memory is missing.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.services.departments import loop as loop_mod
from app.services.departments.charters import SALES, charter_for
from app.services.departments.loop import brief_for, should_wake, validated_decision
from app.services.departments.watchers import last_activity, quiet_leads

NOW = datetime(2026, 10, 10, 12, tzinfo=timezone.utc)


def ago(days):
    return (NOW - timedelta(days=days)).isoformat()


def lead(lid, *, status="contacted", touched=None, staged=None, captured=None, **more):
    return {"id": lid, "status": status, "company_name": f"Co {lid}", "target_domain": f"{lid}.example",
            "last_touch_at": touched, "stage_changed_at": staged, "captured_at": captured or ago(30),
            **more}


# ── what counts as stalled ──────────────────────────────────────────────────

def test_the_latest_of_touch_stage_and_arrival_is_the_last_activity():
    assert last_activity(lead("a", touched=ago(9), staged=ago(2))) == NOW - timedelta(days=2)
    assert last_activity(lead("b", captured=ago(4))) == NOW - timedelta(days=4)


def test_open_leads_quiet_past_the_limit_are_found_quietest_first():
    rows = [lead("fresh", touched=ago(2)), lead("six", touched=ago(6)),
            lead("twelve", touched=ago(12), email="ops@twelve.example", email_verified=True),
            lead("won", status="won", touched=ago(40)),
            lead("lost", status="lost", touched=ago(40)),
            lead("optout", touched=ago(40), do_not_contact=True)]
    found = quiet_leads(rows, NOW, 5)
    assert [f["id"] for f in found] == ["twelve", "six"]
    assert found[0]["days_quiet"] == 12 and found[0]["email"] == "ops@twelve.example"


# ── when the director is woken ──────────────────────────────────────────────

def test_the_same_leads_do_not_wake_the_director_twice():
    last = {"subject_ids": ["a", "b"], "recheck_after": (NOW + timedelta(days=2)).isoformat()}
    assert should_wake(["a", "b"], last, NOW) == (False, "already decided, nothing new")
    assert should_wake(["a"], last, NOW)[0] is False          # one recovered is not news


def test_a_lead_the_last_decision_never_saw_wakes_them():
    last = {"subject_ids": ["a", "b"], "recheck_after": (NOW + timedelta(days=2)).isoformat()}
    wake, why = should_wake(["a", "b", "c"], last, NOW)
    assert wake and "1 not seen" in why


def test_their_own_recheck_date_wakes_them_even_with_nothing_new():
    last = {"subject_ids": ["a"], "recheck_after": (NOW - timedelta(hours=1)).isoformat()}
    assert should_wake(["a"], last, NOW)[0] is True


def test_nothing_found_never_wakes_anyone():
    assert should_wake([], None, NOW)[0] is False


def test_a_decision_a_limit_stopped_is_looked_at_again_not_slept_on():
    last = {"subject_ids": ["a"], "decision": "capped",
            "recheck_after": (NOW + timedelta(days=3)).isoformat()}
    wake, why = should_wake(["a"], last, NOW)
    assert wake and "not started" in why


# ── which parts of a decision are followed ──────────────────────────────────

FOUND = [{"id": i} for i in ("a", "b", "c", "d")]
RUNNING = {"init-1": {"id": "init-1", "name": "Recover stalled leads"}}


def decide(raw, *, new_left=2, active=1, max_leads=3):
    return validated_decision(raw, FOUND, RUNNING, max_leads=max_leads, new_left=new_left,
                              active_count=active, max_active=5)


def test_only_leads_the_watcher_found_are_acted_on_and_never_more_than_the_cap():
    out = decide({"decision": "new", "reason": "worth it", "lead_ids": ["a", "zz", "b", "c", "d"],
                  "name": "Recover", "recheck_in_days": 4})
    assert out["decision"] == "new" and out["acted_on"] == ["a", "b", "c"]
    assert out["recheck_in_days"] == 4


def test_new_work_past_the_weekly_limit_is_recorded_not_followed():
    out = decide({"decision": "new", "reason": "worth it", "lead_ids": ["a"], "name": "Recover"},
                 new_left=0)
    assert out["decision"] == "capped" and "this week's limit" in out["reason"]


def test_new_work_with_five_initiatives_running_is_not_started():
    out = decide({"decision": "new", "reason": "r", "lead_ids": ["a"], "name": "X"}, active=5)
    assert out["decision"] == "capped" and "already running" in out["reason"]


def test_existing_must_be_work_that_is_actually_running():
    ok = decide({"decision": "existing", "reason": "r", "lead_ids": ["a"], "initiative_id": "init-1"})
    assert ok["decision"] == "existing" and ok["initiative_id"] == "init-1"
    # A made-up initiative is not a home for it; it is new work, held to new work's limits.
    made_up = decide({"decision": "existing", "reason": "r", "lead_ids": ["a"],
                      "initiative_id": "nope"}, new_left=0)
    assert made_up["decision"] == "capped"


def test_work_without_a_single_lead_is_not_work():
    out = decide({"decision": "new", "reason": "r", "lead_ids": ["zz"], "name": "X"})
    assert out["decision"] == "ignore" and out["acted_on"] == []


def test_a_decision_that_is_none_of_the_four_starts_nothing():
    for raw in ({}, {"decision": "launch_everything"}, None):
        out = decide(raw)
        assert out["decision"] == "ignore" and out["acted_on"] == []


def test_ignore_and_escalate_are_followed_as_they_are():
    assert decide({"decision": "ignore", "reason": "all inbound noise"})["decision"] == "ignore"
    assert decide({"decision": "escalate", "reason": "needs budget"})["decision"] == "escalate"


# ── a call for each lead ────────────────────────────────────────────────────

def test_each_lead_gets_its_own_call_and_an_unanswered_lead_waits():
    from app.services.departments.loop import normalize_triage
    raw = normalize_triage({"leads": [
        {"id": "a", "action": "act", "why": "asked for a call"},
        {"id": "b", "action": "ask_alex", "why": "wants 40% off"},
        {"id": "zz", "action": "act", "why": "not a lead we found"},
        {"id": "c", "action": "ACT", "why": "case does not matter"},
        {"id": "a", "action": "wait", "why": "a second call for the same lead is ignored"}],
        "home": "new", "name": "Recover"}, ["a", "b", "c", "d"])
    assert raw["decision"] == "new" and raw["lead_ids"] == ["a", "c"]
    assert raw["ask"] == [{"id": "b", "why": "wants 40% off"}]
    assert raw["wait"] == [{"id": "d", "why": "not answered for"}]
    out = decide(raw)
    assert out["acted_on"] == ["a", "c"] and out["ask"] == raw["ask"]


def test_only_questions_for_alex_is_a_request_naming_each_lead():
    from app.services.departments.loop import normalize_triage
    found = [{"id": "a", "company": "Adatum"}, {"id": "b", "company": "Beta"}]
    raw = normalize_triage({"leads": [{"id": "a", "action": "ask_alex", "why": "wants 40% off"},
                                      {"id": "b", "action": "wait", "why": "back on the 20th"}],
                            "question_for_alex": "May we discount?"}, ["a", "b"])
    out = validated_decision(raw, found, {}, max_leads=3, new_left=2, active_count=0, max_active=5)
    assert out["decision"] == "escalate" and out["acted_on"] == ["a"]
    assert out["reason"] == "May we discount? - Adatum: wants 40% off"


def test_nothing_to_act_on_and_nothing_to_ask_is_ignore_with_the_reasons():
    from app.services.departments.loop import normalize_triage
    raw = normalize_triage({"leads": [{"id": "a", "action": "wait", "why": "back on the 20th"}]}, ["a"])
    assert raw["decision"] == "ignore" and raw["reason"] == "back on the 20th"


def test_a_lead_for_alex_beside_work_is_its_own_request_and_not_another_wake(wired, monkeypatch):
    wired["found"] = [{"id": "a", "company": "Acme"}, {"id": "b", "company": "Adatum"}]
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_decide", lambda self, *a, **k: {
        "leads": [{"id": "a", "action": "act", "why": "asked for a call"},
                  {"id": "b", "action": "ask_alex", "why": "wants 40% off"}],
        "home": "new", "name": "Recover", "recheck_in_days": 4})
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_open_step", staticmethod(
        lambda cid, dept, decision, found, now: {"id": "s1", "initiative_id": "i1"}))
    worked = []
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_work",
                        lambda self, *a: worked.append(a[4]["acted_on"]))
    loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co"}, now=NOW)
    main, request = wired["store"].recorded
    assert main["decision"] == "new" and main["acted_on"] == ["a"] and worked == [["a"]]
    assert request["decision"] == "escalate" and request["acted_on"] == ["b"]
    assert request["reason"] == "Adatum: wants 40% off" and request["payload"]["beside"] is True
    assert request["recheck_after"] == (NOW + timedelta(days=4)).isoformat()


def test_the_director_sees_what_the_founder_said_about_the_last_follow_up(wired, monkeypatch):
    seen = {}
    wired["follow_ups"] = {"a": {"status": "turned down by the founder", "founder_said": "too pushy"}}

    def capture(self, company, dept, charter, director, found, *a, **k):
        seen["found"] = found
        return {}

    monkeypatch.setattr(loop_mod.DepartmentLoop, "_decide", capture)
    loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co"}, now=NOW)
    assert seen["found"][0]["last_follow_up"]["founder_said"] == "too pushy"
    assert "last_follow_up" not in seen["found"][1]


def test_the_team_is_handed_the_leads_exactly_as_the_pipeline_has_them():
    found = quiet_leads([lead("x", touched=ago(9), email="jo@x.example", email_verified=None,
                              name="Jo Park", contact_title="Head of Ops")], NOW, 5)
    text = brief_for(found, ["x"])
    assert "lead_id x" in text and "company Co x" in text and "site x.example" in text
    assert "contact Jo Park (Head of Ops)" in text and "email jo@x.example" in text
    assert "address not verified" in text and "quiet 9 days" in text


# ── the charter ─────────────────────────────────────────────────────────────

def test_an_installed_sales_team_works_under_the_sales_charter():
    assert charter_for("Sales") is SALES and charter_for("sales team") is SALES
    assert charter_for("Finance") is None              # not built yet - nothing runs for it


def test_the_sales_director_carries_the_charter_into_every_conversation():
    import inspect
    from app.agents.sales.director import SalesDirector
    assert "SALES_CHARTER.text()" in inspect.getsource(SalesDirector._role_brief)
    assert "Not yours to decide - take it to Alex" in SALES.text()


def test_an_unattended_team_can_queue_outreach_for_approval_and_nothing_more():
    from app.agents.base import EmployeeAgent
    agent = EmployeeAgent.__new__(EmployeeAgent)
    agent.node = {"name": "Casey", "role": "outreach_specialist"}
    agent._restricted, agent._drafts_allowed = True, True
    assert agent._restricted_tool_allowed("send_outreach_email")
    assert not agent._restricted_tool_allowed("launch_campaign")
    assert not agent._restricted_tool_allowed("add_to_outreach_campaign")


# ── the loop around it ──────────────────────────────────────────────────────

class FakeStore:
    def __init__(self, last=None, wakes=0, new=0, missing=False):
        self.last, self.wakes, self.new, self.missing, self.recorded = last, wakes, new, missing, []

    def latest(self, company_id, department, kind, **kwargs):
        if self.missing:
            from app.repositories.department_signal_repository import SignalStoreMissing
            raise SignalStoreMissing("run migration 124")
        if kind.endswith("WEEKLY_REVIEW"):
            # Reviewed this week already, so these tests are about the watchers.
            return getattr(self, "weekly", {"created_at": NOW.isoformat()})
        return self.last

    def count_since(self, company_id, dept, since, decision=None, kinds=None):
        self.counted_kinds = kinds
        return self.new if decision == "new" else self.wakes

    def record(self, row):
        self.recorded.append(row)
        return {**row, "id": "sig-1"}

    def set_outcome(self, *a, **k):
        pass

    def open_requests(self, company_id):
        return getattr(self, "requests", [])


@pytest.fixture
def wired(monkeypatch):
    """The loop with its database and model replaced. Returns the knobs."""
    from app.repositories import department_repository, department_signal_repository
    from app.services.company import guardrail_service

    state = {"store": FakeStore(), "decided": [], "found": [{"id": "a"}, {"id": "b"}]}
    monkeypatch.setattr(guardrail_service.GuardrailService, "get_guardrails",
                        lambda self, cid: {"monitoring_enabled": True, "sales_stale_after_days": 5,
                                           "department_autonomy": {"max_wakes_per_day": 4}})
    monkeypatch.setattr(department_repository.DepartmentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(department_repository.DepartmentRepository, "get_by_company",
                        lambda self, cid: [{"id": "d-sales", "name": "Sales"},
                                           {"id": "d-fin", "name": "Finance"}])
    monkeypatch.setattr(department_signal_repository, "DepartmentSignalRepository",
                        lambda: state["store"])
    monkeypatch.setattr(loop_mod, "stale_pipeline", lambda cid, now, days: state["found"])
    monkeypatch.setattr(loop_mod, "waiting_on_founder", lambda cid: state.get("waiting", set()))
    monkeypatch.setattr(loop_mod, "last_follow_ups", lambda cid, ids: state.get("follow_ups", {}))
    from app.services.departments import meetings
    monkeypatch.setattr(meetings.MeetingWork, "run", lambda self, *a: state.get("meetings", {}))
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_director",
                        staticmethod(lambda dept, charter: {"name": "Dana", "role": "sales_director"}))

    def fake_decide(self, *a, **k):
        state["decided"].append(1)
        return {"decision": "ignore", "reason": "inbound noise", "recheck_in_days": 7}

    monkeypatch.setattr(loop_mod.DepartmentLoop, "_decide", fake_decide)
    from app.repositories import initiative_repository
    monkeypatch.setattr(initiative_repository.InitiativeRepository, "__init__", lambda self: None)
    monkeypatch.setattr(initiative_repository.InitiativeRepository, "with_steps", lambda self, cid: [])
    return state


def test_a_decision_is_recorded_with_everything_the_director_was_shown(wired):
    out = loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co", "name": "Z"}, now=NOW)
    assert out == {"ignore": 1}                          # Sales only: Finance has no charter
    row = wired["store"].recorded[0]
    assert row["subject_ids"] == ["a", "b"] and row["decision"] == "ignore"
    assert row["payload"]["found"] == wired["found"] and row["reason"] == "inbound noise"
    assert row["recheck_after"] == (NOW + timedelta(days=7)).isoformat()


def test_already_decided_leads_cost_one_query_and_no_model(wired):
    wired["store"].last = {"subject_ids": ["a", "b"],
                           "recheck_after": (NOW + timedelta(days=3)).isoformat()}
    out = loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co"}, now=NOW)
    assert out == {"remembered": 1} and wired["decided"] == [] and wired["store"].recorded == []


def test_a_director_woken_too_often_today_is_left_alone(wired):
    wired["store"].wakes = 4
    out = loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co"}, now=NOW)
    assert out == {"wake_capped": 1} and wired["decided"] == []
    # Only the director's quiet-lead wakes count - discovery runs must not spend the budget.
    assert wired["store"].counted_kinds == (loop_mod.STALE_PIPELINE,)


def test_without_its_memory_the_loop_stays_off(wired):
    wired["store"].missing = True
    out = loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co"}, now=NOW)
    assert out == {"no_memory": 1} and wired["decided"] == []


def test_a_quiet_pipeline_wakes_nobody(wired):
    wired["found"] = []
    out = loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co"}, now=NOW)
    assert out == {"quiet": 1} and wired["decided"] == []


def test_paused_sales_department_does_not_work(wired, monkeypatch):
    from app.repositories.department_repository import DepartmentRepository
    monkeypatch.setattr(DepartmentRepository, "get_by_company", lambda self, cid: [
        {"id": "d-sales", "name": "Sales", "status": "paused"}])
    assert loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co"}, now=NOW) == {}
    assert wired["decided"] == []


def test_failed_review_does_not_prevent_booked_meeting_work(wired, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("review unavailable")
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_weekly_or_watch", broken)
    wired["meetings"] = {"prepared": 1}
    assert loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co"}, now=NOW) == {
        "failed": 1, "prepared": 1}


# ── done means a follow-up is waiting for every lead acted on ───────────────

def test_a_lead_counts_as_covered_only_by_an_outreach_approval_for_it():
    from app.services.departments.loop import uncovered
    approvals = [{"type": "outreach_email", "payload": {"lead_id": "a"}},
                 {"type": "landing_page_publish", "payload": {"lead_id": "b"}},
                 {"type": "outreach_email", "payload": {}}]
    assert uncovered(["a", "b", "c"], approvals) == ["b", "c"]
    assert uncovered(["a"], approvals) == []


def test_research_with_an_unreadable_site_uses_nothing_found_by_name(monkeypatch):
    from app.agents.sales.sdr import SalesDevelopmentRep
    from app.services.outreach import public_contacts

    sdr = SalesDevelopmentRep.__new__(SalesDevelopmentRep)
    sdr.node = {"role": "sales_development_rep"}
    searched = []
    sdr.web_research = lambda queries: searched.append(queries) or "Northwind Group loan $219M"
    monkeypatch.setattr(public_contacts, "read_page", lambda url: None)
    out, action = sdr._research_prospect({"company_name": "Northwind Logistics",
                                          "domain": "https://www.northwindlogistics.example/"})
    assert out["identified"] is False and searched == []
    assert action["type"] == "prospect_unidentified"


def test_research_with_a_readable_site_is_anchored_on_it(monkeypatch):
    from app.agents.sales.sdr import SalesDevelopmentRep
    from app.services.outreach import public_contacts

    sdr = SalesDevelopmentRep.__new__(SalesDevelopmentRep)
    sdr.node = {"role": "sales_development_rep"}
    seen = {}
    sdr.web_research = lambda queries: "some search results"

    def capture(instruction, evidence, **k):
        seen["evidence"], seen["instruction"] = evidence, instruction
        return {}

    sdr._llm_json_ctx = capture
    sdr._empty_llm = lambda name: ({"success": False}, {"type": "error"})
    monkeypatch.setattr(public_contacts, "read_page",
                        lambda url: {"text": "Acme makes billing software for clinics."})
    sdr._research_prospect({"company_name": "Acme", "domain": "acme.io"})
    assert seen["evidence"].startswith("THEIR OWN SITE (acme.io)")
    assert "similar name is a different business" in seen["instruction"]


def test_the_research_tool_runs_once_per_lead_rather_than_being_asked_for(monkeypatch):
    """Asked to research every account, the researcher called no tool and reported that it
    had. So the loop calls the tool itself, for each lead."""
    from app.agents import registry
    from app.services.departments.loop import DepartmentLoop

    calls = []

    class FakeSDR:
        def _research_prospect(self, args):
            calls.append(args)
            return ({"content": f"research on {args['company_name']}"}, {})

    monkeypatch.setattr(registry, "agent_for", lambda company_id, node: FakeSDR())
    leads = [{"id": "a", "company": "Acme", "domain": "acme.io"},
             {"id": "b", "company": "", "domain": "beta.io"}]
    text = DepartmentLoop._research({"id": "co"}, {"id": "d", "name": "Sales"},
                                    {"role": "sales_development_rep"}, leads)
    assert [c["domain"] for c in calls] == ["acme.io", "beta.io"]
    assert "### Acme (lead_id a)\nresearch on Acme" in text and "### beta.io (lead_id b)" in text


def test_an_outreach_draft_with_a_gap_in_it_is_refused_not_queued(monkeypatch):
    from app.agents.sales.outreach_specialist import OutreachSpecialist
    from app.services.workflow import approval_service

    casey = OutreachSpecialist.__new__(OutreachSpecialist)
    casey.node = {"name": "Casey", "role": "outreach_specialist"}
    casey.company_id = "co"
    casey._lead_for = lambda lead_id, to: None
    raised = []
    monkeypatch.setattr(approval_service.ApprovalService, "request_approval",
                        lambda self, **k: raised.append(k) or {"id": "ap"})
    for body in ("Here is the link: [demo link]. Best, Rahul",
                 "Hi Sam, happy to walk you through it. Best, [Your Name]"):
        out, action = casey._send_outreach_email(
            {"to": "buy@contoso.example", "subject": "Demo", "body": body})
        assert action.get("type") == "error" and "Not queued" in str(out), body
    assert raised == []


def test_a_lead_whose_follow_up_waits_for_the_founder_is_not_stalled_on_sales(wired):
    """Measured: three leads with follow-ups already queued were picked again and given a
    second follow-up each, when one new lead woke the director."""
    wired["found"] = [{"id": "a"}, {"id": "b"}, {"id": "new"}]
    wired["waiting"] = {"a", "b"}
    loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co"}, now=NOW)
    assert wired["store"].recorded[0]["subject_ids"] == ["new"]


# ── what the department's work led to ───────────────────────────────────────

def _row(acted, found):
    return {"id": "sig-1", "department": "Sales", "created_at": "2026-10-04T10:00:00+00:00",
            "acted_on": acted, "payload": {"found": found}}


def test_results_count_what_became_of_each_follow_up_and_each_lead():
    from app.services.departments.loop import results_line, results_of

    found = [{"id": "a", "company": "Acme", "status": "contacted"},
             {"id": "b", "company": "Beta", "status": "qualified"},
             {"id": "c", "company": "Cora", "status": "replied"},
             {"id": "d", "company": "Dune", "status": "contacted"}]
    leads_now = {"a": {"status": "replied"}, "b": {"status": "qualified"},
                 "c": {"status": "lost"}, "d": {"status": "contacted"}}
    approvals = [
        {"type": "outreach_email", "status": "pending", "payload": {"lead_id": "a"}, "created_at": "1"},
        {"type": "outreach_email", "status": "approved", "payload": {"lead_id": "a"}, "created_at": "2"},
        {"type": "outreach_email", "status": "rejected", "payload": {"lead_id": "b"}, "created_at": "1"},
        {"type": "outreach_email", "status": "pending", "payload": {"lead_id": "c"}, "created_at": "1"},
        {"type": "landing_page_publish", "status": "approved", "payload": {"lead_id": "d"}, "created_at": "1"},
    ]
    r = results_of(_row(["a", "b", "c", "d"], found), leads_now, approvals)
    c = r["counts"]
    assert (c["approved"], c["rejected"], c["waiting for approval"], c["never queued"]) == (1, 1, 1, 1)
    assert c["replied"] == 1 and c["moved forward"] == 1 and c["closed"] == 1
    line = results_line(r)
    assert line.startswith("Sales followed up 4 stalled leads on 2026-10-04")
    assert "1 replied" in line and "1 rejected" in line


def test_nothing_moved_is_said_as_that():
    from app.services.departments.loop import results_line, results_of
    r = results_of(_row(["a"], [{"id": "a", "status": "contacted"}]), {"a": {"status": "contacted"}}, [])
    assert "no lead has moved yet" in results_line(r) and "1 never queued" in results_line(r)


# ── what a department raises reaches Alex, and Alex's answer reaches it back ─

def test_alex_sees_what_departments_raised_and_what_their_work_led_to():
    from app.agents.ceo.prompt import build_system_prompt
    text = build_system_prompt(
        company={"name": "Zavorik"}, connected_integrations=[], departments=[],
        department_report={
            "requests": [{"id": "sig-9", "department": "Sales", "created_at": "2026-10-05T09:00:00",
                          "reason": "Recovering these needs a paid contact finder.",
                          "payload": {"found": [{"id": "a"}, {"id": "b"}]}}],
            "results": ["Sales followed up 4 stalled leads on 2026-10-04: follow-ups 2 approved"]})
    assert "WHAT YOUR DEPARTMENTS NEED FROM YOU" in text
    assert "[sig-9] Sales asks you (2026-10-05, it was looking at 2 stalled lead(s))" in text
    assert "Sales followed up 4 stalled leads" in text
    assert "kind=department_request" in text


def test_alex_answering_is_one_kind_of_resolve_not_a_tool_of_its_own():
    from app.agents.ceo.tools import TOOLS
    names = [t["function"]["name"] for t in TOOLS]
    assert "resolve_department_request" not in names
    resolve = next(t for t in TOOLS if t["function"]["name"] == "resolve")
    assert "department_request" in resolve["function"]["parameters"]["properties"]["kind"]["enum"]


def test_the_director_decides_with_its_earlier_results_and_alexs_answer(wired, monkeypatch):
    seen = {}

    def capture(self, company, dept, charter, director, found, active, after_days,
                max_leads, new_left, *, recent=None, answer=None):
        seen["recent"], seen["answer"] = recent, answer
        return {"decision": "ignore", "reason": "r"}

    monkeypatch.setattr(loop_mod.DepartmentLoop, "_decide", capture)
    wired["store"].recent_work = lambda cid, department=None: [{"id": "r1", "acted_on": ["a"]}]
    wired["store"].answered = lambda cid, dept, kind: {"reason": "need budget", "outcome_note": "no"}
    monkeypatch.setattr(loop_mod, "measure", lambda cid, rows: [
        {"department": "Sales", "decided_on": "2026-10-04", "counts": {
            "acted_on": 1, "approved": 1, "rejected": 0, "waiting for approval": 0,
            "never queued": 0, "moved forward": 0, "replied": 0, "closed": 0}, "leads": []}])
    loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co"}, now=NOW)
    assert "Sales followed up 1 stalled lead" in seen["recent"][0]["summary"]
    assert seen["answer"]["outcome_note"] == "no"


# ── what a draft says about our product ─────────────────────────────────────

def _casey(judge_says):
    import json
    from types import SimpleNamespace
    from app.agents.sales.outreach_specialist import OutreachSpecialist

    casey = OutreachSpecialist.__new__(OutreachSpecialist)
    casey.node = {"name": "Casey", "role": "outreach_specialist"}
    casey._run_messages = [{"role": "user", "content": "Lead asked: does it work with HubSpot?"}]
    casey._grounded_context = lambda *a, **k: "OUR COMPANY - Zavorik. An AI organization OS."
    resp = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=json.dumps({"claims": judge_says})))])
    return casey, resp


def test_a_product_claim_nobody_made_is_caught(monkeypatch):
    casey, resp = _casey([
        {"sentence": "Zavorik's AI OS can sync with HubSpot's CRM and marketing tools.",
         "asserts": "Zavorik integrates with HubSpot", "treats_it_as": "states"},
        # Names the topic, answers nothing: not blocked.
        {"sentence": "You asked about HubSpot and I will confirm.",
         "asserts": "Zavorik integrates with HubSpot", "treats_it_as": "checks"},
        # No fact written out: not a claim, whatever it was called.
        {"sentence": "Happy to send the details over.", "asserts": "", "treats_it_as": "states"}])
    monkeypatch.setattr("app.agents.base.llm", lambda *a, **k: resp)
    out = casey._unsupported_product_claims(
        "HubSpot", "Hi Dev, Zavorik's AI OS can sync with HubSpot's CRM and marketing tools. "
                   "You asked about HubSpot and I will confirm. Happy to send the details over. "
                   "Best, Rahul")
    assert out == ["Zavorik's AI OS can sync with HubSpot's CRM and marketing tools."]


def test_a_judge_that_misquotes_or_fails_cannot_block_a_draft(monkeypatch):
    casey, resp = _casey([{"sentence": "Zavorik guarantees 3x pipeline growth.",   # not in the email
                           "asserts": "3x growth", "treats_it_as": "states"}])
    monkeypatch.setattr("app.agents.base.llm", lambda *a, **k: resp)
    assert casey._unsupported_product_claims("Hi", "Hi Dev, I'll confirm and come back. Rahul") == []
    monkeypatch.setattr("app.agents.base.llm",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert casey._unsupported_product_claims("Hi", "Hi Dev. Rahul") == []


# ── a refused draft is explained, and what only the company can answer goes up ─

def test_the_writer_is_told_why_its_last_draft_was_not_queued():
    from app.services.departments.loop import refusal_note
    lead = {"id": "p", "company": "Proseware"}
    claim = refusal_note(lead, {"kind": "claims", "what": ["Zavorik syncs with HubSpot."]})
    assert 'Proseware: it said "Zavorik syncs with HubSpot."' in claim
    assert "say you will confirm" in claim
    gap = refusal_note(lead, {"kind": "gaps", "what": ["[demo link]"]})
    assert '"[demo link]"' in gap and "without the gap" in gap


def test_a_draft_with_a_product_claim_is_queued_with_the_claim_named(monkeypatch):
    """Flagged, not refused: as a hard gate the judge starved the pipeline."""
    from app.agents.sales.outreach_specialist import OutreachSpecialist
    from app.services.workflow import approval_service
    monkeypatch.setattr("app.repositories.company_repository.CompanyRepository.get_by_id",
                        lambda self, cid: {"id": cid, "guardrails": {}})

    casey = OutreachSpecialist.__new__(OutreachSpecialist)
    casey.node = {"name": "Casey", "role": "outreach_specialist", "department_id": "d"}
    casey.company_id = "co"
    casey._lead_for = lambda lead_id, to: None
    casey._record_outbound = lambda *a, **k: False
    casey._unsupported_product_claims = lambda s, b: ["We can offer 40% off the annual plan."]
    raised = []
    monkeypatch.setattr(approval_service.ApprovalService, "request_approval",
                        lambda self, **k: raised.append(k) or {"id": "ap", "title": k["title"]})
    out, action = casey._send_outreach_email(
        {"to": "vp@adatum.example", "subject": "Your plan", "lead_id": "ad",
         "body": "Hi Lia, We can offer 40% off the annual plan. Best, Rahul"})
    assert action["type"] == "approval_requested"
    assert raised[0]["payload"]["claims_to_check"] == ["We can offer 40% off the annual plan."]
    assert raised[0]["title"].endswith("CHECK: claims about our product not on file")
    assert casey._refused_drafts == [{"lead_id": "ad", "to": "vp@adatum.example", "kind": "flagged",
                                      "what": ["We can offer 40% off the annual plan."]}]



# ── the work itself, end to end with fakes ──────────────────────────────────

def test_the_work_runs_research_then_writing_and_reports_flagged_claims(monkeypatch):
    """Walks _work all the way through, so a helper it calls cannot go missing unnoticed."""
    from app.repositories import agent_repository, department_signal_repository, initiative_repository
    from app.services.company import initiative_runner

    lead_a = {"id": "a", "company": "Acme", "domain": "acme.example", "status": "contacted",
              "days_quiet": 9, "contact": "Jo", "contact_title": "", "email": "jo@acme.example",
              "email_verified": None, "source": "agent", "last_stage_by": "", "notes": "asked price"}
    lead_b = {**lead_a, "id": "b", "company": "Beta", "email": ""}
    team = [{"role": "sales_development_rep", "name": "Jordan"},
            {"role": "outreach_specialist", "name": "Casey"}]
    monkeypatch.setattr(agent_repository.AgentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(agent_repository.AgentRepository, "get_by_department", lambda self, d: team)
    marked, told = [], {}
    monkeypatch.setattr(initiative_repository.InitiativeRepository, "__init__", lambda self: None)
    monkeypatch.setattr(initiative_repository.InitiativeRepository, "set_step_status",
                        lambda self, sid, cid, status, why=None: marked.append((status, why)))
    monkeypatch.setattr(department_signal_repository, "DepartmentSignalRepository",
                        lambda: type("S", (), {"set_outcome": lambda *a, **k: None})())
    monkeypatch.setattr(initiative_runner.InitiativeRunner, "_approvals_since", staticmethod(
        lambda cid, since: [{"type": "outreach_email", "payload": {"lead_id": "a"},
                             "title": "Send outreach email to jo@acme.example: Price"}]))
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_research",
                        staticmethod(lambda company, dept, node, leads: "### Acme\nsite unreadable"))
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_specialist", staticmethod(
        lambda company, dept, charter, node, task: (
            "queued one", [{"lead_id": "a", "kind": "flagged", "what": ["We integrate with X."]}])))
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_sender", staticmethod(lambda c: "Rahul, Zavorik"))
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_tell", staticmethod(
        lambda *a, **k: told.update(k)))
    status = loop_mod.DepartmentLoop()._work(
        {"id": "co", "name": "Zavorik"}, {"id": "d", "name": "Sales"}, SALES,
        {"name": "Dana"}, {"acted_on": ["a", "b"], "reason": "worth it"},
        [lead_a, lead_b], {"id": "step-1", "brief": "", "initiative_name": "Recover"},
        {"id": "sig-1"})
    # Acme is covered; Beta has no address - so the step is honest about it.
    assert status == "blocked" and marked[0][1] == "No email on file for Beta"
    assert told["to_check"] == [("Acme", ["We integrate with X."])]
    assert told["makers"] == ["Jordan", "Casey"]


def test_a_lead_the_writer_skipped_gets_a_pass_of_its_own(monkeypatch):
    from app.repositories import agent_repository, department_signal_repository, initiative_repository
    from app.services.company import initiative_runner

    base = {"status": "contacted", "days_quiet": 9, "contact": "", "contact_title": "",
            "email_verified": True, "source": "agent", "last_stage_by": "", "notes": "", "domain": ""}
    leads = [{**base, "id": i, "company": c, "email": f"x@{i}.example"}
             for i, c in (("a", "Acme"), ("b", "Beta"), ("c", "Proseware"))]
    monkeypatch.setattr(agent_repository.AgentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(agent_repository.AgentRepository, "get_by_department", lambda self, d: [
        {"role": "outreach_specialist", "name": "Casey"}])
    marked, briefs, queued = [], [], ["a"]
    monkeypatch.setattr(initiative_repository.InitiativeRepository, "__init__", lambda self: None)
    monkeypatch.setattr(initiative_repository.InitiativeRepository, "set_step_status",
                        lambda self, sid, cid, status, why=None: marked.append(status))
    monkeypatch.setattr(department_signal_repository, "DepartmentSignalRepository",
                        lambda: type("S", (), {"set_outcome": lambda *a, **k: None})())
    monkeypatch.setattr(initiative_runner.InitiativeRunner, "_approvals_since", staticmethod(
        lambda cid, since: [{"type": "outreach_email", "payload": {"lead_id": i}} for i in queued]))

    def write(company, dept, charter, node, task):
        briefs.append([l["id"] for l in leads if f"lead_id {l['id']} " in task])
        if len(briefs) > 1:
            queued.extend(briefs[-1])           # handed one lead, the writer queues it
        return "queued", []

    monkeypatch.setattr(loop_mod.DepartmentLoop, "_specialist", staticmethod(write))
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_sender", staticmethod(lambda c: "Rahul, Zavorik"))
    monkeypatch.setattr(loop_mod.DepartmentLoop, "_tell", staticmethod(lambda *a, **k: None))
    status = loop_mod.DepartmentLoop()._work(
        {"id": "co"}, {"id": "d", "name": "Sales"}, SALES, {"name": "Dana"},
        {"acted_on": ["a", "b", "c"], "reason": "r"}, leads,
        {"id": "s", "brief": "", "initiative_name": "Recover"}, {"id": "sig"})
    assert briefs == [["a", "b", "c"], ["b"], ["c"]] and status == "done" and marked == ["done"]


def test_curly_typography_in_the_draft_still_matches_the_judges_quote(monkeypatch):
    casey, resp = _casey([{"sentence": "Zavorik's AI OS can sync with HubSpot's CRM - today.",
                           "asserts": "Zavorik integrates with HubSpot", "treats_it_as": "states"}])
    monkeypatch.setattr("app.agents.base.llm", lambda *a, **k: resp)
    out = casey._unsupported_product_claims(
        "Re", "Hi Dev, Zavorik’s AI OS can sync with HubSpot’s CRM — today. Rahul")
    assert out == ["Zavorik's AI OS can sync with HubSpot's CRM - today."]


def test_a_lead_waiting_on_alex_is_not_raised_again(wired, monkeypatch):
    seen = {}
    wired["store"].requests = [{"department": "Sales", "acted_on": ["b"]},
                               {"department": "Marketing", "acted_on": ["a"]}]

    def capture(self, company, dept, charter, director, found, *a, **k):
        seen["found"] = [f["id"] for f in found]
        return {}

    monkeypatch.setattr(loop_mod.DepartmentLoop, "_decide", capture)
    loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co"}, now=NOW)
    assert seen["found"] == ["a"]          # another department's request does not hold Sales back


def test_rejecting_a_department_request_as_an_approval_reports_nothing_reviewed(monkeypatch):
    """Live: Alex 'rejected' a Sales request three times through review_approval; each was
    shown to the founder as an approval rejected, and Sales never got the answer."""
    from app.agents.ceo.agent import CeoAgent
    from app.repositories import department_signal_repository
    from app.services.workflow import approval_service

    alex = CeoAgent.__new__(CeoAgent)
    alex.company_id = "co"
    monkeypatch.setattr(approval_service.ApprovalService, "__init__", lambda self: None)
    monkeypatch.setattr(approval_service.ApprovalService, "review_approval", lambda self, *a, **k: None)
    monkeypatch.setattr(department_signal_repository, "DepartmentSignalRepository", lambda: type(
        "S", (), {"open_requests": lambda self, cid: [
            {"id": "req-1", "department": "Sales", "reason": "Adatum wants 40% off"}]})())
    result, action = alex._not_an_approval("req-1")
    assert action["type"] == "error" and result["success"] is False
    assert "resolve(kind=department_request" in result["error"] and "Adatum" in result["error"]
    result, action = alex._not_an_approval("nope")
    assert "Nothing was approved or rejected" in result["error"] and action["type"] == "error"


def test_an_answer_from_alex_since_the_last_decision_wakes_them():
    last = {"subject_ids": ["a", "b"], "created_at": ago(1),
            "recheck_after": (NOW + timedelta(days=3)).isoformat()}
    answered_now = {"recheck_after": NOW.isoformat()}
    assert should_wake(["a", "b"], last, NOW, answered_now) == (True, "Alex answered what they raised")
    # Already decided with it in front of them: the same answer does not wake them again.
    answered_before = {"recheck_after": ago(2)}
    assert should_wake(["a", "b"], last, NOW, answered_before)[0] is False
