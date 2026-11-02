"""The competitor dossier's founder-facing sections: metrics, scorecard, head-to-head,
trajectory, full SWOT and the "so what".

Two of these carry real fabrication risk and are pinned here:
  - scores are OUR 0-10 read, never a measured metric, so the page must say so and every
    score must show what it is based on;
  - the head-to-head "us" column describes OUR product, which no search can supply - a wrong
    claim about ourselves is the one error a founder spots instantly, so an absent brand
    profile has to render as "not on file" rather than a guess.
"""

import pytest

import app.agents.marketing  # noqa: F401  - import the agents package first (circular import)
from app.agents.marketing.schemas import parse_report
from app.services.analytics.report_renderer import render_dossier_html
from app.services.analytics.research_deliverable_service import ResearchDeliverableService

SVC = ResearchDeliverableService()


def _dossier(**fields):
    return parse_report("competitor_dossier", {"competitor": "Ahrefs", **fields})


def _html(report):
    return render_dossier_html(
        SVC._report_to_spec("competitor_dossier", "Ahrefs Competitor Dossier", report))


# ── scores ──────────────────────────────────────────────────────────────────────

def test_scores_render_with_their_basis_and_an_assessment_disclaimer():
    report = _dossier(scores=[
        {"dimension": "SEO data depth", "score": 10, "rationale": "Largest live index found."},
        {"dimension": "AI", "score": 4, "rationale": "Brand Radar is new."},
    ])
    html = _html(report)
    assert html.count('class="scorerow"') == 2
    assert "not a measured metric" in html
    assert "Largest live index found." in html


def test_score_out_of_range_is_rejected():
    """A 0-10 dimension must stay 0-10; a 15/10 would print as an overflowing bar."""
    with pytest.raises(Exception):
        _dossier(scores=[{"dimension": "AI", "score": 15}])


def test_unscorable_dimension_is_simply_absent():
    """No scores means no scorecard section - not a row of placeholder 5/10s."""
    assert "Scorecard" not in [s["heading"] for s in
                               SVC._report_to_spec("competitor_dossier", "t", _dossier())["sections"]]


# ── head-to-head ────────────────────────────────────────────────────────────────

def test_comparison_grid_renders_verdict_glyphs_and_extra_columns():
    report = _dossier(comparison=[
        {"feature": "AI SEO", "us": "yes", "competitor": "no", "others": ["Semrush: partial"]},
    ])
    html = _html(report)
    assert "<th>Capability</th>" in html and "<th>Ahrefs</th>" in html
    assert "<th>Semrush</th>" in html
    assert 'class="vy"' in html and 'class="vn"' in html and 'class="vp"' in html


def test_unknown_us_column_is_shown_as_such_not_guessed():
    html = _html(_dossier(comparison=[
        {"feature": "White-label reporting", "us": "not on file", "competitor": "partial"},
    ]))
    assert "not on file" in html


def test_synthesis_is_told_to_say_not_on_file_without_a_brand_profile():
    """The instruction has to reach the model, or it will fill the column from thin air."""
    from app.agents.marketing.research_engine import InvestigationPlan, ResearchEngine

    engine = ResearchEngine("c1", search_fn=lambda *a, **k: {})
    plan = InvestigationPlan(title="t", report_type="competitor_dossier", angles=[], context={})
    captured = {}
    engine._llm_json = lambda prompt, **kw: captured.setdefault("p", prompt) and {}
    engine._synthesise(plan, [])
    assert "nothing on file" in captured["p"]
    assert "do NOT guess what our own product does" in captured["p"]

    plan_with = InvestigationPlan(title="t", report_type="competitor_dossier", angles=[],
                                  context={"our_company": "Agentra: AI marketing OS."})
    captured.clear()
    engine._synthesise(plan_with, [])
    assert "Agentra: AI marketing OS." in captured["p"]


# ── trajectory ──────────────────────────────────────────────────────────────────

def test_timeline_renders_each_period_with_clickable_sources():
    report = _dossier(timeline=[
        {"period": "2025", "event": "Brand Radar",
         "sources": [{"label": "ahrefs.com", "url": "https://ahrefs.com/brand-radar"}]},
        {"period": "Apr 2023", "event": "Usage-based pricing"},
    ])
    html = _html(report)
    assert html.count('class="evitem"') == 2
    assert "Apr 2023" in html
    assert 'href="https://ahrefs.com/brand-radar"' in html


# ── the "so what" ───────────────────────────────────────────────────────────────

def test_key_takeaways_render_and_drive_the_chat_handback():
    report = _dossier(key_takeaways=["Weak in social media", "Pricing is high at the top end"])
    assert 'class="takeaways"' in _html(report)
    # The hand-back to chat must prefer the takeaways over any headline we could pick.
    assert SVC._summary_points("competitor_dossier", report) == [
        "Weak in social media", "Pricing is high at the top end"]


def test_full_section_set_is_ordered_facts_then_judgement():
    """Facts first, then our read of them - a founder scans down to the conclusions."""
    report = _dossier(
        overview=[{"headline": "Bootstrapped"}],
        firmographics=[{"headline": "~170 employees"}],
        scores=[{"dimension": "AI", "score": 4, "rationale": "new"}],
        comparison=[{"feature": "AI SEO", "us": "yes", "competitor": "no"}],
        timeline=[{"period": "2025", "event": "Brand Radar"}],
        opportunities=[{"headline": "AI search shift"}],
        threats=[{"headline": "Free GSC tooling"}],
        moat=[{"headline": "Owned crawler"}],
        counter_moves=["Lead with AI automation"],
    )
    headings = [s["heading"] for s in
                SVC._report_to_spec("competitor_dossier", "t", report)["sections"]]
    for h in ("Overview", "Company Metrics", "Scorecard", "Head-to-Head", "Trajectory",
              "Opportunities", "Threats", "Moat", "Where We Can Win"):
        assert h in headings, h
    assert headings.index("Company Metrics") < headings.index("Scorecard")
    assert headings.index("Moat") < headings.index("Where We Can Win")


def test_markdown_export_carries_the_new_sections():
    report = _dossier(
        key_takeaways=["Weak in social"],
        firmographics=[{"headline": "~170 employees"}],
        scores=[{"dimension": "AI", "score": 4, "rationale": "new"}],
        comparison=[{"feature": "AI SEO", "us": "yes", "competitor": "no"}],
        timeline=[{"period": "2025", "event": "Brand Radar"}],
    )
    md = SVC._to_markdown("competitor_dossier", "Ahrefs Competitor Dossier", report)
    for marker in ("### Key takeaways", "### Company metrics", "### Scorecard",
                   "### Head-to-head", "### Trajectory", "not a measured metric"):
        assert marker in md, marker


# ── competitive alerts (diff against the previous dossier) ──────────────────────

def test_alerts_are_computed_by_diffing_the_previous_dossier(tmp_path, monkeypatch):
    """An alert is only worth the name if it is verifiably new, so it is diffed, never
    model-written - a model asked "what changed?" will happily invent a change."""
    import app.services.analytics.research_deliverable_service as mod
    monkeypatch.setattr(mod, "_STORAGE_ROOT", tmp_path)
    svc = mod.ResearchDeliverableService()

    def pub(report):
        return svc.publish("c1", department_id=None, agent_role="r",
                           report_type="competitor_dossier",
                           title="Ahrefs Competitor Dossier", report=report)

    pub(_dossier(pricing_signals=[{"headline": "Starter is $29/mo"}],
                 products=[{"headline": "Site Explorer"}]))

    now = _dossier(pricing_signals=[{"headline": "Starter is $39/mo"}],
                   products=[{"headline": "Site Explorer"},
                             {"headline": "Shipped an MCP server"}])
    pub(now)

    kinds = {(a.kind, a.section, a.headline) for a in now.alerts}
    # A moved price is ONE confirmed change carrying its previous value - not a "new" and a
    # "removed" that the reader has to pair up themselves.
    assert ("changed", "Pricing", "Starter is $39/mo") in kinds
    assert not any(a.kind == "removed" and "$29" in a.headline for a in now.alerts)
    price = next(a for a in now.alerts if a.kind == "changed")
    assert "$29" in (price.detail or "")
    assert ("new", "Product", "Shipped an MCP server") in kinds
    # Unchanged entries must stay quiet, or the panel is noise.
    assert not any(a.headline == "Site Explorer" for a in now.alerts)


def test_first_dossier_on_a_competitor_has_no_alerts(tmp_path, monkeypatch):
    import app.services.analytics.research_deliverable_service as mod
    monkeypatch.setattr(mod, "_STORAGE_ROOT", tmp_path)
    report = _dossier(pricing_signals=[{"headline": "Starter is $29/mo"}])
    mod.ResearchDeliverableService().publish(
        "c1", department_id=None, agent_role="r", report_type="competitor_dossier",
        title="t", report=report)
    assert report.alerts == []


def test_a_different_competitor_is_not_diffed_against(tmp_path, monkeypatch):
    import app.services.analytics.research_deliverable_service as mod
    monkeypatch.setattr(mod, "_STORAGE_ROOT", tmp_path)
    svc = mod.ResearchDeliverableService()
    svc.publish("c1", department_id=None, agent_role="r", report_type="competitor_dossier",
                title="t", report=_dossier(pricing_signals=[{"headline": "Starter is $29/mo"}]))
    semrush = parse_report("competitor_dossier",
                           {"competitor": "Semrush", "pricing_signals": [{"headline": "Pro is $139/mo"}]})
    svc.publish("c1", department_id=None, agent_role="r", report_type="competitor_dossier",
                title="t", report=semrush)
    assert semrush.alerts == []


# ── evidence panel ──────────────────────────────────────────────────────────────

def test_evidence_panel_shows_the_verbatim_quote_next_to_the_claim():
    report = _dossier(pricing_signals=[{
        "headline": "Starter is $29/mo",
        "sources": [{"label": "Help Center", "url": "https://help.ahrefs.com/starter",
                     "excerpt": "The Starter plan is billed at $29 per month."}],
    }])
    html = _html(report)
    assert '<details class="evpanel">' in html
    assert "The Starter plan is billed at $29 per month." in html
    assert 'href="https://help.ahrefs.com/starter"' in html


def test_no_quote_means_no_panel():
    """A source without an excerpt must not render an empty "show quotes" affordance."""
    report = _dossier(pricing_signals=[{
        "headline": "Starter is $29/mo",
        "sources": [{"label": "Help Center", "url": "https://help.ahrefs.com/starter"}]}])
    assert 'class="evpanel"' not in _html(report)


# ── 90-day plan ─────────────────────────────────────────────────────────────────

def test_action_plan_groups_by_horizon_in_calendar_order():
    report = _dossier(action_plan=[
        {"horizon": "60-90 days", "action": "Undercut at Enterprise"},
        {"horizon": "0-30 days", "action": "Ship white-label reporting", "rationale": "Their gap."},
        {"horizon": "30-60 days", "action": "Launch a trial"},
    ])
    html = _html(report)
    assert html.count('class="acgroup"') == 3
    assert html.index("0-30 days") < html.index("30-60 days") < html.index("60-90 days")
    assert "Their gap." in html


def test_horizon_is_matched_on_its_numbers_not_a_phrase_list():
    """"first 30 days", "Days 0-30" and "month 1" are the same bucket."""
    html = _html(_dossier(action_plan=[
        {"horizon": "first 30 days", "action": "A"},
        {"horizon": "Days 0-30", "action": "B"},
    ]))
    assert html.count('class="acgroup"') == 1


# ── the duplication regression ──────────────────────────────────────────────────

def test_whole_report_judgement_is_not_synthesised_per_chunk():
    """Chunked synthesis splits evidence by angle. A whole-report judgement cannot come from
    one angle's slice, and every chunk answers it anyway - concatenating produced the same
    comparison grid three times (18 rows for 6 features) and nine takeaways."""
    from app.agents.marketing.research_engine import ResearchEngine

    assert {"scores", "comparison", "key_takeaways", "counter_moves", "action_plan"} <= \
        ResearchEngine._WHOLE_REPORT_FIELDS
