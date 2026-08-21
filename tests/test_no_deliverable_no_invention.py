"""When the specialist built nothing, the reply must not build it instead."""

from app.agents.ceo.agent import _delegation_user_instruction, _tool_refused_anywhere


def _refusal_run():
    """What a writer returns when the request has no client, no numbers, no permission to
    invent them: it refuses, says what it needs, and publishes nothing."""
    return {
        "output": ("I can't finish the case study without the core facts. To run the "
                   "write_case_study tool I need: 1. The trailer manufacturer's name. "
                   "2. The specific SEO challenges they faced. 3. Any measurable outcomes "
                   "from our work. Once you provide those I'll generate it in one step."),
        "actions": [],
        "delegations": [{
            "to": "content_writer", "name": "Blake", "actions": [
                {"type": "error", "tool": "write_case_study", "agent": "content_writer"}],
            "delegations": [], "artifacts": [],
        }],
    }


def _instruction(result, artifacts=(), assets=()):
    return _delegation_user_instruction(
        result=result, connect_suggestions=[], artifacts=list(artifacts),
        generated_assets=list(assets), specialist_name="Blake", dept_name="Marketing")


def test_a_refusal_two_levels_down_is_found():
    """The specialist sits below the director, so the reply never saw its error directly."""
    assert _tool_refused_anywhere(_refusal_run())
    assert not _tool_refused_anywhere({"actions": [], "delegations": []})


def test_the_reply_is_told_not_to_write_the_deliverable_itself():
    """Blake refused, and the reply then produced a full case study - a named client, a
    website, a twelve-month results table and a testimonial signed by a VP of Sales who does
    not exist - presented as "the draft Blake produced"."""
    instruction = _instruction(_refusal_run())

    assert "NOTHING WAS PRODUCED" in instruction
    assert "Do NOT write the deliverable yourself" in instruction
    assert "Never invent a client name, a metric, a date or a quote" in instruction
    assert "draft" in instruction          # and not as a draft or an example either


def test_a_long_confident_refusal_is_not_mistaken_for_output():
    """Judging by prose length counted the refusal as a deliverable, which is why the
    reply believed it had something to present."""
    from app.agents.ceo.agent import _has_real_deliverable

    run = _refusal_run()
    assert _has_real_deliverable(run, [], [])          # length alone says yes
    assert "NOTHING WAS PRODUCED" in _instruction(run)  # the error action says no


def test_a_real_deliverable_is_left_alone():
    run = {"output": "Here is the finished case study." * 10,
           "actions": [], "delegations": []}
    assert "NOTHING WAS PRODUCED" not in _instruction(
        run, artifacts=[{"name": "case-study.md", "report_id": "r1"}])


def test_files_present_outrank_an_error_elsewhere_in_the_run():
    """One tool failing while another shipped a file is not "nothing was produced"."""
    run = _refusal_run()
    assert "NOTHING WAS PRODUCED" not in _instruction(
        run, artifacts=[{"name": "case-study.md", "report_id": "r1"}])
