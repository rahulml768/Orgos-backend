"""The assessment pass owns every conclusion in a dossier - it must not vanish quietly."""

from app.agents.marketing.research_engine import ResearchEngine, InvestigationPlan


def _engine(responses):
    """An engine whose only live call - the model - returns `responses` in order."""
    eng = ResearchEngine.__new__(ResearchEngine)
    calls = []

    def fake(prompt, *, temperature, max_tokens=3800):
        calls.append(prompt)
        return responses[min(len(calls) - 1, len(responses) - 1)]

    eng._llm_json = fake
    eng._calls = calls
    return eng


_PLAN = InvestigationPlan(title="Ahrefs", report_type="competitor_dossier", angles=[])
_MERGED = {"overview": [{"headline": "Bootstrapped"}], "products": [{"headline": "Site Explorer"}]}
_JUDGEMENT = {"key_takeaways": ["Their scope is narrow"], "strengths": [{"headline": "Crawler"}]}


def test_conclusions_come_through_on_the_normal_path():
    out = _engine([_JUDGEMENT])._synthesise_judgement(_PLAN, _MERGED)
    assert out["key_takeaways"] == ["Their scope is narrow"]


def test_a_wrapped_response_is_unwrapped_rather_than_discarded():
    """Asked for eleven fields at once the model sometimes nests them under a key of its
    own. Filtering the top level alone found nothing, so the whole assessment was dropped
    over a container name and the dossier published with no conclusions at all."""
    out = _engine([{"judgement": _JUDGEMENT}])._synthesise_judgement(_PLAN, _MERGED)
    assert out["key_takeaways"] == ["Their scope is narrow"]
    assert "strengths" in out


def test_an_empty_first_answer_is_retried_once():
    """This single call produces the SWOT, scorecard, comparison grid, plan and takeaways.
    Losing all of it to one truncated response is worth another attempt."""
    eng = _engine([{}, _JUDGEMENT])
    out = eng._synthesise_judgement(_PLAN, _MERGED)
    assert out["key_takeaways"] == ["Their scope is narrow"]
    assert len(eng._calls) == 2
    assert "top level" in eng._calls[1]        # the retry says how to shape it


def test_it_gives_up_after_one_retry_rather_than_looping():
    eng = _engine([{}, {}])
    assert eng._synthesise_judgement(_PLAN, _MERGED) == {}
    assert len(eng._calls) == 2


def test_no_facts_means_no_call_at_all():
    eng = _engine([_JUDGEMENT])
    assert eng._synthesise_judgement(_PLAN, {}) == {}
    assert eng._calls == []


def test_a_report_without_conclusions_says_so_instead_of_looking_finished():
    """Rendering nothing let a dossier ship its facts with every conclusion missing and no
    sign anything had failed."""
    from app.services.analytics.report_renderer import _takeaways

    assert "did not complete" in _takeaways([])
    assert "did not complete" not in _takeaways(["A real conclusion"])
