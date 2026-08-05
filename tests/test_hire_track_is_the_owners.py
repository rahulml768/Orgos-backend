"""The track is the owner's decision, and the tools have to make that true.

The role brief already said it, in about as plain a sentence as prose allows: open with
the track unsettled, lead with the fork, stop and hand back, invent nothing. The agent set
hire_type='human' for a role nobody had called human, skipped the question entirely, and
then filled in the salary, location, time zone and benefits that only a human hire needs.

It was not ignoring the brief so much as following the tools, which said the opposite: the
schema offered it a hire_type to fill in, and the tool's own result told it to go and
delegate sourcing. A field an agent can fill is a decision it will make, and a tool result
is the freshest instruction in the context. So these are tests about the tools.
"""

import inspect

from app.agents.hr.director import HRDirector


def _director(store=None, task="i need a QA engineer as an agent, and a human one too"):
    d = HRDirector.__new__(HRDirector)
    d.company_id = "test-co"
    d.node = {"name": "Harper", "department_id": "hr-dept"}
    d._resolve_department_id = lambda name: "eng-dept" if name else None
    d._legitimacy_check = lambda title, mission: (True, "")
    # What was actually said to the agent. Quotes are checked against it, so a test that
    # leaves it empty is testing a director nobody spoke to.
    d._task = task
    return d


class _never_called:
    """A service the test asserts is never reached - the refusal happens before any write."""

    def open_requisition(self, *a, **k):
        raise AssertionError("a requisition was opened despite the refusal")


def _tool(name):
    d = HRDirector.__new__(HRDirector)
    d.node = {"name": "Harper", "department_id": "hr"}
    d._team_lines = lambda: ""
    for t in HRDirector._extra_tools(d):
        fn = t.get("function", t)
        if fn.get("name") == name:
            return fn
    raise AssertionError(f"{name} is not a tool on the HR director")


# ── What the agent is allowed to say ─────────────────────────────────────────

def test_a_track_may_only_be_written_with_the_owner_s_words():
    """The field is still there - the owner does sometimes say up front. What it costs now
    is a quote, and quoting somebody who never spoke is not something done by accident."""
    params = _tool("open_requisition").get("parameters", {}).get("properties", {})
    assert "hire_type" in params and "owner_said" in params


def test_a_bare_track_with_nobody_behind_it_is_refused(monkeypatch):
    """Exactly what went wrong: 'human' written for a role nobody had called human."""
    monkeypatch.setattr("app.agents.hr.director.HiringService", _never_called)
    res, _ = _director()._open_requisition(
        {"title": "QA Engineer", "hire_type": "human", "mission": "own quality"})

    assert "error" in res
    assert "do not choose for them" in res["error"]


def test_saying_nothing_opens_it_unsettled(monkeypatch):
    opened = {}

    class FakeService:
        def open_requisition(self, company_id, title, **kw):
            opened.update(kw)
            return {"id": "req1", "title": title, "hire_type": kw.get("hire_type")}

    monkeypatch.setattr("app.agents.hr.director.HiringService", FakeService)
    res, _ = _director()._open_requisition({"title": "QA Engineer", "mission": "own quality"})

    assert opened["hire_type"] == "either"
    assert res["track"] == "unconfirmed"


def test_a_quote_the_owner_never_said_is_refused(monkeypatch):
    """What actually shipped: handed a field for the owner's words, the agent wrote the
    single word "Human" into it and carried on. A field an agent can fill is a decision it
    will make, however the field is labelled - so the quote is checked against the request."""
    monkeypatch.setattr("app.agents.hr.director.HiringService", _never_called)
    d = _director(task="i need to hire a seo analyst for marketing team")
    res, _ = d._open_requisition(
        {"title": "SEO Analyst", "hire_type": "human", "owner_said": "Human"})

    assert "error" in res
    assert "your inference rather than their decision" in res["error"]
    assert res["they_said"].startswith("i need to hire")


def test_a_plausible_paraphrase_is_still_not_a_quote(monkeypatch):
    monkeypatch.setattr("app.agents.hr.director.HiringService", _never_called)
    d = _director(task="i need an seo analyst for marketing")
    res, _ = d._open_requisition(
        {"title": "SEO Analyst", "hire_type": "human",
         "owner_said": "the owner wants a person for this"})

    assert "error" in res


def test_an_owner_who_already_said_is_not_asked_again(monkeypatch):
    """'I want a QA engineer as an agent' is an answer. Asking it back is not caution."""
    opened = {}

    class FakeService:
        def open_requisition(self, company_id, title, **kw):
            opened.update(kw)
            return {"id": "req1", "hire_type": kw.get("hire_type")}

    monkeypatch.setattr("app.agents.hr.director.HiringService", FakeService)
    res, _ = _director(task="i want a QA engineer as an agent")._open_requisition(
        {"title": "QA Engineer", "hire_type": "agent",
         "owner_said": "i want a QA engineer as an agent"})

    assert opened["hire_type"] == "agent"
    assert res["track"] == "agent"
    assert "do not ask the track question again" in res["instruction"]
    assert "no comp" in res["instruction"]          # straight onto the native-agent path
    assert opened["role_spec"]["track_confirmed"]["owner_said"].startswith("i want")


def test_either_is_the_absence_of_an_answer_not_a_fourth_choice(monkeypatch):
    """Passing 'either' must not read as a decision that skips the question."""
    class FakeService:
        def open_requisition(self, company_id, title, **kw):
            return {"id": "req1", "hire_type": kw.get("hire_type")}

    monkeypatch.setattr("app.agents.hr.director.HiringService", FakeService)
    res, _ = _director()._open_requisition({"title": "QA", "hire_type": "either"})

    assert res["track"] == "unconfirmed"


def test_opening_tells_the_agent_to_stop_and_ask_not_to_start_sourcing(monkeypatch):
    """Unsettled open is BACKUP only - Alex normally asked first. Still must not source."""
    class FakeService:
        def open_requisition(self, company_id, title, **kw):
            return {"id": "req1"}

    monkeypatch.setattr("app.agents.hr.director.HiringService", FakeService)
    res, _ = _director()._open_requisition({"title": "QA Engineer"})
    said = res["instruction"].lower()

    assert "stop" in said
    assert "backup" in said
    assert "delegate sourcing" not in said
    for track in ("human", "native ai agent", "paid external agent"):
        assert track in said


def test_harper_brief_defers_primary_track_ask_to_alex():
    """Harper must not re-own the fork Alex already asked in the founder chat."""
    d = HRDirector.__new__(HRDirector)
    d.node = {"name": "Harper", "department_id": "hr"}
    d._build_team_brief = lambda: "  - (test team)"
    brief = d._role_brief().lower()
    assert "alex" in brief
    assert "do not ask the track question again" in brief
    assert "backup only" in brief


def test_opening_names_what_cannot_be_stated_yet(monkeypatch):
    """A native agent needs no salary or location, so until the track is known there is
    nothing those numbers could belong to."""
    class FakeService:
        def open_requisition(self, company_id, title, **kw):
            return {"id": "req1"}

    monkeypatch.setattr("app.agents.hr.director.HiringService", FakeService)
    res, _ = _director()._open_requisition({"title": "QA Engineer"})
    blocked = " ".join(res["blocked_until_track_confirmed"]).lower()

    assert "comp" in blocked and "location" in blocked
    assert "sourcing" in blocked


# ── Recording the owner's answer ─────────────────────────────────────────────

def test_a_track_cannot_be_recorded_without_the_owner_s_words():
    """Otherwise nobody can later tell whether 'human' was asked for or filled in."""
    res, _ = _director()._confirm_hire_track(
        {"requisition_id": "req1", "hire_type": "human", "owner_said": ""})

    assert "error" in res
    assert "do not choose for them" in res["error"]


def test_an_invented_track_is_refused():
    res, _ = _director()._confirm_hire_track(
        {"requisition_id": "req1", "hire_type": "contractor", "owner_said": "a contractor"})
    assert "error" in res


def test_a_confirmed_track_keeps_what_the_owner_said(monkeypatch):
    saved = {}

    class FakeService:
        def confirm_track(self, req_id, hire_type, *, owner_said="", by=None):
            saved.update({"req": req_id, "track": hire_type, "said": owner_said, "by": by})
            return {"id": req_id, "hire_type": hire_type}

    monkeypatch.setattr("app.agents.hr.director.HiringService", FakeService)
    res, _ = _director(task="make it a native agent, I don't want to hire a person"
                       )._confirm_hire_track(
        {"requisition_id": "req1", "hire_type": "agent",
         "owner_said": "make it a native agent, I don't want to hire a person"})

    assert saved["track"] == "agent"
    assert "native agent" in saved["said"]
    assert res["track"] == "agent"


def test_a_native_agent_is_told_it_needs_no_comp_or_sourcing(monkeypatch):
    class FakeService:
        def confirm_track(self, req_id, hire_type, *, owner_said="", by=None):
            return {"id": req_id, "hire_type": hire_type}

    monkeypatch.setattr("app.agents.hr.director.HiringService", FakeService)
    res, _ = _director(task="make it a native agent")._confirm_hire_track(
        {"requisition_id": "req1", "hire_type": "agent", "owner_said": "native agent"})

    assert "no comp" in res["instruction"] and "no sourcing" in res["instruction"]


def test_a_human_track_is_told_the_budget_comes_before_sourcing(monkeypatch):
    """Human track without owner terms surfaces the chat form, not a free-text ask."""
    class FakeService:
        def confirm_track(self, req_id, hire_type, *, owner_said="", by=None):
            return {"id": req_id, "hire_type": hire_type, "title": "SEO Analyst",
                    "role_spec": {}}

    monkeypatch.setattr("app.agents.hr.director.HiringService", FakeService)
    res, action = _director(task="a person please, not an agent")._confirm_hire_track(
        {"requisition_id": "req1", "hire_type": "human", "owner_said": "a person please"})

    assert action["type"] == "hire_terms_intake"
    assert "form" in res["instruction"].lower()
    assert any(f.get("key") == "comp_band" for f in action.get("missing_fields") or [])


# ── Not reaching the gate at all ─────────────────────────────────────────────

def test_scoping_a_role_says_what_comes_next(monkeypatch):
    """It returned the spec and nothing else, so the agent picked its own next step and
    delegated sourcing - never reaching the requisition, and so never reaching the fork."""
    d = _director()
    d._synthesise = lambda *a, **k: "a role spec"
    res, _ = d._scope_role({"need": "an SEO analyst for marketing"})
    said = res["instruction"].lower()

    assert "open_requisition" in said
    assert "stop" in said
    assert "do not delegate" in said


def test_a_hiring_plan_needs_a_real_requisition():
    """The document that looks finished must belong to a job that exists."""
    res, _ = _director()._plan_hiring({"objective": "hire an SEO analyst"})
    assert "error" in res and "requisition_id is required" in res["error"]


def test_a_hiring_plan_is_refused_while_the_track_is_unsettled(monkeypatch):
    """The plan IS the track - a native agent has no sourcing channel or time-to-hire."""
    class FakeService:
        def get_requisition(self, rid):
            return {"id": rid, "title": "SEO Analyst", "hire_type": "either"}

    monkeypatch.setattr("app.agents.hr.director.HiringService", FakeService)
    d = _director()
    d._synthesise = lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("a plan was written for a track nobody chose"))
    res, _ = d._plan_hiring({"objective": "hire", "requisition_id": "req1"})

    assert res["track"] == "unconfirmed"
    assert "different document" in res["error"]


def test_the_plan_takes_its_track_from_the_record_not_from_the_agent(monkeypatch):
    class FakeService:
        def get_requisition(self, rid):
            return {"id": rid, "title": "SEO Analyst", "hire_type": "agent"}

    monkeypatch.setattr("app.agents.hr.director.HiringService", FakeService)
    d = _director()
    seen = {}
    d._synthesise = lambda prompt, **k: seen.setdefault("prompt", prompt) or "plan"
    # A track passed as an argument is not consulted - the tool no longer accepts one.
    res, _ = d._plan_hiring({"objective": "hire", "requisition_id": "req1",
                             "hire_type": "human"})

    assert res["track"] == "agent"
    assert "Hire type: agent" in seen["prompt"]


def test_human_plan_refused_until_owner_terms(monkeypatch):
    """A 6-week plan with US salary tables is not a stand-in for the hire-terms form."""
    class FakeService:
        def get_requisition(self, rid):
            return {"id": rid, "title": "SEO Analyst", "hire_type": "human",
                    "role_spec": {}}

    monkeypatch.setattr("app.agents.hr.director.HiringService", FakeService)
    d = _director()
    d._synthesise = lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("must not synthesise a plan without owner terms"))
    res, action = d._plan_hiring({"objective": "hire", "requisition_id": "req1"})

    assert res["error"] == "owner_terms_required"
    assert "location" in res["missing"] and "comp_band" in res["missing"]
    assert action["type"] == "error"


def test_human_plan_with_terms_still_forbids_inventing_comp(monkeypatch):
    class FakeService:
        def get_requisition(self, rid):
            return {"id": rid, "title": "SEO Analyst", "hire_type": "human",
                    "role_spec": {"owner_terms": {
                        "location": "Mohali", "comp_band": "20k"}}}

    monkeypatch.setattr("app.agents.hr.director.HiringService", FakeService)
    d = _director()
    seen = {}
    d._synthesise = lambda prompt, **k: seen.setdefault("prompt", prompt) or "plan"
    d._plan_hiring({"objective": "hire", "requisition_id": "req1"})

    for field in ("salary", "location", "time zone", "benefit"):
        assert field in seen["prompt"]


# ── The service side ─────────────────────────────────────────────────────────

def test_the_quote_is_stored_next_to_the_track():
    """One write, so a confirmed track can never end up without the words behind it.

    Read off RequisitionService, which owns this method since the hiring engine was split
    - HiringService.confirm_track is now a one-line delegate and its source says nothing
    about what gets written.
    """
    src = inspect.getsource(
        __import__("app.services.hiring", fromlist=["x"]).RequisitionService.confirm_track)
    assert "track_confirmed" in src
    assert "owner_said" in src
