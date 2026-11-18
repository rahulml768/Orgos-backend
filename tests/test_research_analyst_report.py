"""A research job ends with its report file: when the planned report never ran, the job itself is
researched before the hand-back, never a line saying no more tools were needed."""

from app.agents.marketing.research_analyst import ResearchAnalyst

TASK = ("This part of the week is Morgan's (research analyst) - hand it to them.\n"
        "What: Compile a competitor research brief on the top brands and their messaging pillars.\n"
        "Done when: Competitor brief (Markdown) ready to be read.")


def analyst(plan, artifacts=()):
    a = ResearchAnalyst.__new__(ResearchAnalyst)
    a._task, a._plan, a._artifacts, a._run_failed = TASK, list(plan), list(artifacts), False
    a.node, a.company_id, a._children = {"name": "Morgan", "role": "research_analyst"}, "co", []
    asked = []

    def brief(args):
        asked.append(args)
        a._artifacts.append({"report_id": "r1", "files": [{"name": "report.html"}]})
        return ({"success": True, "title": "Top brands and their messaging pillars", "primary_file": "report.html",
                 "headline_points": ["Brand A leads on performance claims."]}, {"type": "research_brief_done"})

    a._tool_research_brief = brief
    return a, asked


def test_a_job_planned_as_a_report_that_ended_without_one_is_researched_before_the_hand_back(monkeypatch):
    monkeypatch.setattr("app.agents.base.EmployeeAgent._result",
                        lambda self, output, actions, delegations: {"output": output})
    a, asked = analyst(["web_search", "research_brief"])
    out = a._result("No clarification needed; no further tool calls are necessary.", [], [])
    assert asked[0]["topic"] == "Compile a competitor research brief on the top brands and their messaging pillars."
    assert "report.html" in out["output"] and "Brand A leads" in out["output"]
    assert "no further tool calls" not in out["output"]
    assert out["artifacts"][0]["report_id"] == "r1"


def test_a_job_with_its_report_a_failed_run_or_no_report_planned_is_left_alone(monkeypatch):
    monkeypatch.setattr("app.agents.base.EmployeeAgent._result",
                        lambda self, output, actions, delegations: {"output": output})
    done, asked = analyst(["research_brief"], artifacts=[{"report_id": "r0", "files": [{"name": "report.html"}]}])
    assert done._result("Here is report.html.", [], [])["output"] == "Here is report.html." and not asked
    chat, asked = analyst(["web_search"])
    assert chat._result("Their pricing page lists two plans.", [], [])["output"] == "Their pricing page lists two plans."
    assert not asked
    failed, asked = analyst(["research_brief"])
    failed._run_failed = True
    assert failed._result("I hit an error.", [], [])["output"] == "I hit an error." and not asked


def test_evidence_ids_in_a_matrix_line_become_links_to_the_pages_they_stand_for():
    from app.agents.marketing.research_engine import EvidenceHit, ResearchEngine
    hits = [EvidenceHit("a", "q", "web", "text", "https://www.brand-a.example/story", "Story"),
            EvidenceHit("a", "q", "web_official", "text", "https://brand-b.example/", "Home"),
            EvidenceHit("a", "q", "web", "text", None, "No page")]
    line = "Innovative performance footwear (Technology) – source: web‑1, web_official-2 and web-3"
    assert ResearchEngine._cite(line, hits) == ("Innovative performance footwear (Technology) "
                                                "([brand-a.example](https://www.brand-a.example/story), "
                                                "[brand-b.example](https://brand-b.example/))")
    assert ResearchEngine._uncite(line) == "Innovative performance footwear (Technology)"
    assert ResearchEngine._cite("No ids here.", hits) == "No ids here."


def test_a_matrix_rival_with_no_best_for_still_gets_a_finding_and_the_table_shows_what_it_stands_on(tmp_path, monkeypatch):
    from app.agents.marketing.research_engine import EvidenceHit, ResearchEngine
    from app.agents.marketing.research_identity import own_company_context
    import app.services.analytics.research_deliverable_service as rds
    own = own_company_context({"name": "Our Co", "description": "Running shoes for road racers."},
                              ["Our Co", "Brand A"])
    engine = ResearchEngine("tenant-1", search_fn=lambda *a: {"items": []})
    plan = type("Plan", (), {"title": "Messaging pillars", "report_type": "comparison_matrix",
                             "context": {"options": ["Our Co", "Brand A"], "own_company": own},
                             "constraints": []})()
    monkeypatch.setattr(engine, "_plan", lambda *a: plan)
    monkeypatch.setattr(engine, "_gather", lambda *a: [
        EvidenceHit("a", "q", "web", "Brand A story", "https://brand-a.example/story", "Brand A story")])
    monkeypatch.setattr(engine, "_synthesise", lambda *a: ({
        "title": plan.title, "criteria": ["Performance"],
        "rows": [{"option": "Brand A", "best_for": "", "pros": ["Speed-first messaging - source: web-1"],
                  "cons": ["Pricing not stated - source: web-1"]}]}, {}))
    report = engine.investigate("comparison_matrix", "Messaging pillars", plan.context).report
    rival = next(r for r in report.rows if r.option == "Brand A")
    assert rival.pros == ["Speed-first messaging ([brand-a.example](https://brand-a.example/story))"]
    assert any(f.headline == "Brand A: Speed-first messaging" for f in report.findings)
    assert next(r for r in report.rows if r.option == "Our Co").notes.endswith("Running shoes for road racers.")
    monkeypatch.setattr(rds, "_STORAGE_ROOT", tmp_path)
    manifest = rds.ResearchDeliverableService().publish("co", department_id=None, agent_role="research_analyst",
                                                        report_type="comparison_matrix", title=plan.title,
                                                        report=report, evidence_count=1)
    md = next(tmp_path.rglob("report.md")).read_text(encoding="utf-8")
    assert "| What it stands on | Gaps |" in md and "Speed-first messaging" in md
    page = next(p for p in tmp_path.rglob("*.html")).read_text(encoding="utf-8")
    assert '<a href="https://brand-a.example/story"' in page and manifest["files"]


def test_a_briefs_summary_is_written_once_over_all_findings_not_stacked_from_each_angle(monkeypatch):
    from app.agents.marketing.research_engine import EvidenceHit, ResearchEngine
    engine = ResearchEngine("tenant-1", search_fn=lambda *a: {"items": []})
    plan = type("Plan", (), {"title": "Messaging pillars", "report_type": "research_brief", "context": {},
                             "constraints": []})()
    hits = [EvidenceHit("brand-a", "q", "web", "A", "https://a.example/", "A"),
            EvidenceHit("brand-b", "q", "web", "B", "https://b.example/", "B")]
    asked_for = []

    def chunk(plan_, evidence, only_fields=None):
        asked_for.append(sorted(only_fields or []))
        name = evidence[0].angle_key
        return ({"findings": [{"headline": f"{name} leads on speed"}],
                 "executive_summary": [f"No pillars found for {name}"]}, {})

    monkeypatch.setattr(engine, "_synthesise", chunk)
    monkeypatch.setattr(engine, "_llm_json", lambda prompt, **k: {
        "executive_summary": ["brand-a and brand-b both lead on speed."], "recommended_actions": ["Test speed."]})
    merged, _ = engine._synthesise_chunked(plan, hits)
    assert merged["executive_summary"] == ["brand-a and brand-b both lead on speed."]
    assert all("executive_summary" not in fields for fields in asked_for)
    # With no judgement, the findings themselves are the summary - never an empty one.
    monkeypatch.setattr(engine, "_llm_json", lambda prompt, **k: {})
    merged, _ = engine._synthesise_chunked(plan, hits)
    assert sorted(merged["executive_summary"]) == ["brand-a leads on speed", "brand-b leads on speed"]


def test_a_briefs_judgement_is_not_told_about_a_comparison_grid_it_does_not_have(monkeypatch):
    from app.agents.marketing.research_engine import ResearchEngine
    engine = ResearchEngine("tenant-1", search_fn=lambda *a: {"items": []})
    prompts = []
    monkeypatch.setattr(engine, "_llm_json", lambda prompt, **k: prompts.append(prompt) or {"executive_summary": ["x"]})
    brief = type("Plan", (), {"title": "Pillars", "report_type": "research_brief", "context": {}, "constraints": []})()
    engine._synthesise_judgement(brief, {"findings": [{"headline": "A leads on speed"}]})
    assert "OUR COMPANY: nothing on file" not in prompts[-1] and "executive_summary" in prompts[-1]
    dossier = type("Plan", (), {"title": "Rival", "report_type": "competitor_dossier", "context": {"competitor": "Rival"},
                                "constraints": []})()
    engine._synthesise_judgement(dossier, {"findings": [{"headline": "Rival leads on speed"}]})
    assert "OUR COMPANY: nothing on file" in prompts[-1]


def test_a_planned_query_left_as_a_template_is_never_searched_and_a_brief_is_not_planned_as_a_dossier(monkeypatch):
    from app.agents.marketing.research_engine import ResearchEngine
    engine = ResearchEngine("tenant-1", search_fn=lambda *a: {"items": []})
    prompts = []
    monkeypatch.setattr(engine, "_llm_json", lambda prompt, **k: prompts.append(prompt) or {"angles": [
        {"key": "profile", "queries": ['site:linkedin.com/company "[Company Name]" employees',
                                       'site:companywebsite.com "Our customers"']},
        {"key": "market", "queries": ["agency work management software positioning", "{brand} pricing"]}]})
    plan = engine._plan("research_brief", "Top competitors and their positioning", {})
    assert [(a.key, a.queries) for a in plan.angles] == [("market", ["agency work management software positioning"])]
    assert "HARD NUMBERS" not in prompts[-1] and "never as one unnamed company's profile" in prompts[-1]
    engine._plan("competitor_dossier", "Rival dossier", {"competitor": "Rival"})
    assert "HARD NUMBERS" in prompts[-1]


def test_a_matrix_row_whose_notes_came_back_as_its_sources_still_validates():
    from app.agents.marketing.schemas import parse_report
    report = parse_report("comparison_matrix", {"title": "T", "rows": [
        {"option": "Brand A", "notes": [{"label": "Brand A pricing", "url": "https://a.example/pricing"},
                                        {"label": "Review"}], "best_for": ["Agencies"]}]})
    assert report.rows[0].notes == "[Brand A pricing](https://a.example/pricing); Review"
    assert report.rows[0].best_for == "Agencies"


def test_a_quoted_name_placeholder_is_a_placeholder():
    from app.agents.marketing.research_engine import ResearchEngine
    assert ResearchEngine._PLACEHOLDER.search('site:g2.com "companyname" "pros" "cons"')
    assert not ResearchEngine._PLACEHOLDER.search("agency project management software pricing")


def test_the_jobs_brief_knows_whose_job_it_is_and_its_result_counts_as_read(monkeypatch):
    monkeypatch.setattr("app.agents.base.EmployeeAgent._result",
                        lambda self, output, actions, delegations: {"output": output})
    a, asked = analyst(["compare_matrix"])
    a._agents = type("Agents", (), {"get_company": staticmethod(
        lambda cid: {"name": "Our Co", "description": "Project software for agencies."})})()
    a._run_messages = [{"role": "system", "content": "s"}]
    a._result("Done.", [], [])
    assert "Project software for agencies." in asked[0]["context"]["our_company"]
    assert "Brand A leads" in a._run_messages[-1]["content"]


def test_bracketed_evidence_ids_anywhere_in_a_line_become_links():
    from app.agents.marketing.research_engine import EvidenceHit, ResearchEngine
    hits = [EvidenceHit("a", "q", "web", "t", "https://a.example/p", "A"),
            EvidenceHit("a", "q", "web", "t", "https://b.example/q", "B")]
    line = "From the product page (web‑1) and an agency ad (web-2, web-9)."
    assert ResearchEngine._cite(line, hits) == ("From the product page ([a.example](https://a.example/p)) and an "
                                                "agency ad ([b.example](https://b.example/q)).")


def test_a_jobs_brief_that_could_not_run_says_so_instead_of_claiming_the_work_was_done(monkeypatch):
    import app.core.tavily_client as tavily
    monkeypatch.setattr("app.agents.base.EmployeeAgent._result",
                        lambda self, output, actions, delegations: {"output": output})
    monkeypatch.setattr(tavily, "unavailable_reason", lambda within_s=0: "Web search is unavailable right now.")
    a, _ = analyst(["research_brief"])
    a._tool_research_brief = lambda args: ({"error": "no evidence"}, {"type": "error"})
    out = a._result("No further tool calls are necessary.", [], [])["output"]
    assert out == "There is no report yet. Web search is unavailable right now."
