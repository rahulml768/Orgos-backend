"""A research job delivers the one report its deliverable names, on every run: asked twice for
the same competitor brief, it once came back as a brief and once as a table of brands each
marked "not found", with a row called "us"."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.agents.marketing.research_analyst import ResearchAnalyst
from app.agents.marketing.research_identity import as_named

TASK = ("What: Compile a competitor research brief on the top brands and their messaging pillars.\n"
        "Done when: Competitor brief (Markdown) ready to be read.")
NAMES = ("recall", "web_search", "research_brief", "compare_matrix", "competitor_dossier", "scrape_website")
TOOLS = [{"type": "function", "function": {"name": n, "description": f"{n} report", "parameters": {}}}
         for n in NAMES]


def analyst():
    a = ResearchAnalyst.__new__(ResearchAnalyst)
    a.node, a.company_id = {"name": "Morgan", "role": "research_analyst"}, "co"
    return a


def reply(text):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text, tool_calls=None))])


def choose(monkeypatch, answer):
    seen = []

    def fake(messages, *a, **k):
        seen.append(messages)
        if isinstance(answer, Exception):
            raise answer
        return reply(answer)

    monkeypatch.setattr("app.agents.marketing.research_analyst.llm", fake)
    return seen


def test_a_plan_listing_two_reports_keeps_the_one_the_deliverable_names(monkeypatch):
    seen = choose(monkeypatch, '{"report": "research_brief"}')
    plan = analyst()._one_report(TASK, ["recall", "web_search", "compare_matrix", "research_brief"], TOOLS)
    assert plan == ["recall", "web_search", "research_brief"]
    asked = seen[0][1]["content"]
    assert "Competitor brief (Markdown)" in asked
    assert "compare_matrix: compare_matrix report" in asked and "web_search" not in asked


def test_a_plan_with_the_wrong_report_gets_the_one_the_deliverable_names(monkeypatch):
    choose(monkeypatch, 'Answer: {"report": "research_brief"}')
    assert analyst()._one_report(TASK, ["web_search", "compare_matrix"], TOOLS) == ["web_search", "research_brief"]


@pytest.mark.parametrize("answer", ['{"report": "write_a_poem"}', "no idea", RuntimeError("provider down")])
def test_an_undecided_choice_keeps_the_brief_if_planned_and_otherwise_the_plans_report(monkeypatch, answer):
    choose(monkeypatch, answer)
    a = analyst()
    assert a._one_report(TASK, ["compare_matrix", "research_brief"], TOOLS) == ["research_brief"]
    assert a._one_report(TASK, ["web_search", "competitor_dossier"], TOOLS) == ["web_search", "competitor_dossier"]


def test_a_job_with_no_report_planned_is_not_given_one(monkeypatch):
    seen = choose(monkeypatch, '{"report": "research_brief"}')
    assert analyst()._one_report(TASK, ["scrape_website"], TOOLS) == ["scrape_website"]
    assert not seen


def test_once_the_report_is_settled_the_other_reports_are_not_offered(monkeypatch):
    monkeypatch.setattr("app.agents.base.EmployeeAgent._scope_tools", lambda self, all_tools, task: list(all_tools))
    a = analyst()
    a._plan = []
    assert len(a._scope_tools(TOOLS, TASK)) == len(TOOLS)
    a._plan = ["web_search", "research_brief"]
    assert [t["function"]["name"] for t in a._scope_tools(TOOLS, TASK)] == [
        "recall", "web_search", "research_brief", "scrape_website"]


def test_the_first_call_of_a_run_is_offered_only_the_report_the_plan_settled_on(monkeypatch):
    from app.agents import base
    monkeypatch.setattr(base.EmployeeAgent, "_scope_tools", lambda self, all_tools, task: list(all_tools))
    a = analyst()
    a.depth, a._children, a._job, a._orch_emit = 1, [], None, None
    a._artifacts = []
    a._load_memory = lambda task: ""
    a._tools = lambda: TOOLS
    a._make_plan = lambda task, tools: ["web_search", "research_brief"]
    a._system_prompt = lambda *args: "Research."
    a._execute = MagicMock(return_value=({"success": True}, {"type": "research_brief_done"}))
    a._remember_workflow = MagicMock()
    a._final_synthesis = MagicMock(return_value="The brief is in report.html.")
    a._result = lambda output, actions, delegations: {"output": output}
    offered = []

    def model(messages, tools, *args, **kwargs):
        offered.append([t["function"]["name"] for t in tools or []])
        return reply("The brief is in report.html.")

    monkeypatch.setattr(base, "llm", model)
    a.run(TASK)
    assert offered and "compare_matrix" not in offered[0] and "research_brief" in offered[0]


@pytest.mark.parametrize("options,expected", [
    (["Brand A", "us"], ["Brand A", "Our Co"]),
    (["Brand A", "Our brand"], ["Brand A", "Our Co"]),
    (["Brand A", "Our Co (us)"], ["Brand A", "Our Co"]),
    (["Us (Our Co)", "Brand A"], ["Our Co", "Brand A"]),
    (["Our Co", "us", "Brand A"], ["Our Co", "Brand A"]),
    (["US", "India"], ["US", "India"]),
    (["Brand A (US)", "Brand A (India)"], ["Brand A (US)", "Brand A (India)"]),
    (["Usewell", "Wefly"], ["Usewell", "Wefly"]),
])
def test_us_in_a_comparison_is_our_stored_name(options, expected):
    assert as_named(options, "Our Co") == expected


def test_us_without_a_stored_name_is_left_out():
    assert as_named(["Brand A", "us", "Brand B"], "") == ["Brand A", "Brand B"]


def test_a_matrix_given_us_compares_our_stored_profile_not_a_row_called_us(monkeypatch):
    monkeypatch.setattr("app.core.tavily_client.unavailable_reason", lambda **k: "")
    a = analyst()
    calls = []
    a._agents = SimpleNamespace(get_company=lambda cid: {
        "name": "Our Co", "website": "https://ourco.example", "description": "Running shoes for road racers."})
    a._run_and_publish = lambda report_type, intent, context: calls.append(context) or ({"success": True}, {})
    a._tool_compare_matrix({"title": "Messaging pillars", "options": ["Brand A", "Brand B", "us"]})
    assert calls[0]["options"] == ["Brand A", "Brand B", "Our Co"]
    assert calls[0]["own_company"]["options"] == ["Our Co"]
    assert "Running shoes for road racers." in calls[0]["our_company"]
