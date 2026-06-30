from app.agents.tool_parse import parse_embedded_tool_calls, strip_embedded_tool_markup


def test_parse_dsml_delegate():
    sample = (
        "Alright, handing off.\n"
        "<|DSML|>invoke name=\"delegate_to_department\">\n"
        "<|DSML|>parameter name=\"department\">Marketing</|DSML|>parameter>\n"
        "<|DSML|>parameter name=\"task\">Webinar for OrgOS</|DSML|>parameter>\n"
        "</|DSML|>invoke>"
    )
    parsed = parse_embedded_tool_calls(sample)
    assert len(parsed) == 1
    assert parsed[0][0] == "delegate_to_department"
    assert parsed[0][1]["department"] == "Marketing"
    assert "Webinar" in parsed[0][1]["task"]
    assert "DSML" not in strip_embedded_tool_markup(sample)


def test_strip_fullwidth_dsml_tool_calls():
    sample = (
        "Morgan\n"
        "<｜｜DSML｜｜tool_calls>\n"
        "<｜｜DSML｜｜invoke name=\"use_external_tool\">\n"
        "<｜｜DSML｜｜parameter name=\"provider\">google_slides</｜｜DSML｜｜parameter>\n"
        "</｜｜DSML｜｜invoke>\n"
        "</｜｜DSML｜｜tool_calls>"
    )
    cleaned = strip_embedded_tool_markup(sample)
    assert "DSML" not in cleaned
    assert cleaned == "Morgan"
    parsed = parse_embedded_tool_calls(sample)
    assert len(parsed) == 1
    assert parsed[0][0] == "use_external_tool"
