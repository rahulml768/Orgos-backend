from app.workflows.renderer import render_template


def test_render_inputs_and_step_output():
    state = {"steps": {"brief": {"output": "Launch Q3 campaign"}}}
    inputs = {"goal": "Grow leads", "audience": "SMBs"}
    text = render_template(
        "Goal: {{goal}}. Audience: {{audience}}. Brief: {{brief.output}}",
        inputs,
        state,
    )
    assert "Grow leads" in text
    assert "SMBs" in text
    assert "Launch Q3" in text


def test_marketing_seed_count():
    from app.workflows.seeds.marketing_workflows import MARKETING_WORKFLOW_SEEDS
    assert len(MARKETING_WORKFLOW_SEEDS) == 20
    slugs = {w["slug"] for w in MARKETING_WORKFLOW_SEEDS}
    assert len(slugs) == 20
