"""Sage exposes a focused optimization toolkit and never fabricates funnel math."""

from app.agents.marketing.demand_gen_specialist import DemandGenSpecialist


NEW_TOOLS = {
    "optimize_offer",
    "optimize_cta",
    "analyze_form",
    "analyze_funnel",
    "generate_ab_tests",
    "lead_source_attribution",
}


def test_optimization_tools_are_grouped_by_job():
    agent = DemandGenSpecialist.__new__(DemandGenSpecialist)
    families = agent._capability_families()

    assert set(families["OPTIMIZE"][1]) == {
        "optimize_offer", "optimize_cta", "analyze_form", "generate_ab_tests",
    }
    assert set(families["MEASURE"][1]) == {
        "analyze_funnel", "lead_source_attribution",
    }


def test_all_optimization_tools_are_exposed_to_sage():
    agent = DemandGenSpecialist.__new__(DemandGenSpecialist)
    names = {item["function"]["name"] for item in agent._extra_tools()}
    assert NEW_TOOLS <= names


def test_funnel_analysis_calculates_exact_dropoffs():
    analysis = DemandGenSpecialist._funnel_analysis([
        {"name": "Landing-page views", "count": 1000},
        {"name": "Form starts", "count": 400},
        {"name": "Leads", "count": 200},
        {"name": "Customers", "count": 20},
    ])

    assert analysis["transitions"][0]["drop"] == 600
    assert analysis["transitions"][0]["drop_rate"] == 60.0
    assert analysis["biggest_drop"]["from"] == "Leads"
    assert analysis["biggest_drop"]["drop_rate"] == 90.0


def test_form_metrics_use_only_supplied_counts():
    metrics = DemandGenSpecialist._form_metrics(
        page_views=1000, form_starts=250, submissions=100,
    )

    assert metrics["start_rate"] == 25.0
    assert metrics["completion_rate"] == 40.0
    assert metrics["abandonment_rate"] == 60.0
    assert metrics["view_to_submission_rate"] == 10.0
    assert metrics["data_issues"] == []


def test_form_metrics_do_not_calculate_from_impossible_counts():
    metrics = DemandGenSpecialist._form_metrics(
        page_views=100, form_starts=120, submissions=130,
    )

    assert metrics["data_issues"]
    assert metrics["completion_rate"] is None
    assert metrics["abandonment_rate"] is None


def test_funnel_analysis_flags_impossible_stage_growth():
    analysis = DemandGenSpecialist._funnel_analysis([
        {"name": "Leads", "count": 10},
        {"name": "Demos", "count": 20},
    ])

    transition = analysis["transitions"][0]
    assert transition["data_issue"] is True
    assert transition["drop_rate"] is None


def test_lead_source_prefers_utm_then_detail_then_source():
    assert DemandGenSpecialist._lead_source({
        "utm": {"source": "Google Ads"},
        "source_detail": "pricing-page",
        "source": "form",
    }) == "Google Ads"
    assert DemandGenSpecialist._lead_source({
        "utm": {},
        "source_detail": "LinkedIn",
        "source": "form",
    }) == "LinkedIn"
    assert DemandGenSpecialist._lead_source({"source": "email"}) == "email"
    assert DemandGenSpecialist._lead_source({}) == "Unattributed"
