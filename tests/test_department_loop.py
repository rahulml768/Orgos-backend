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
    assert charter_for("Marketing") is None            # not built yet - nothing runs for it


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

    def latest(self, *a):
        if self.missing:
            from app.repositories.department_signal_repository import SignalStoreMissing
            raise SignalStoreMissing("run migration 124")
        return self.last

    def count_since(self, company_id, dept, since, decision=None):
        return self.new if decision == "new" else self.wakes

    def record(self, row):
        self.recorded.append(row)
        return {**row, "id": "sig-1"}

    def set_outcome(self, *a, **k):
        pass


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
                                           {"id": "d-mkt", "name": "Marketing"}])
    monkeypatch.setattr(department_signal_repository, "DepartmentSignalRepository",
                        lambda: state["store"])
    monkeypatch.setattr(loop_mod, "stale_pipeline", lambda cid, now, days: state["found"])
    monkeypatch.setattr(loop_mod, "waiting_on_founder", lambda cid: state.get("waiting", set()))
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
    assert out == {"ignore": 1}                          # Sales only: Marketing has no charter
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


def test_without_its_memory_the_loop_stays_off(wired):
    wired["store"].missing = True
    out = loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co"}, now=NOW)
    assert out == {"no_memory": 1} and wired["decided"] == []


def test_a_quiet_pipeline_wakes_nobody(wired):
    wired["found"] = []
    out = loop_mod.DepartmentLoop().run_for_company("co", company={"id": "co"}, now=NOW)
    assert out == {"quiet": 1} and wired["decided"] == []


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
