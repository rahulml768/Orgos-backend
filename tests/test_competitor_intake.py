"""Competitors come from the founder, or they do not come at all.

The rule these tests hold down: a name reaches the company only if the founder gave it.
There is no search, no inference and no fallback - an empty competitor list is a true
statement about what we know, and filling it in ourselves would trade a known gap for an
unknown error.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.services.content import competitor_intake as ci
from app.services.content.competitor_intake import CompetitorIntake


def _svc() -> CompetitorIntake:
    svc = CompetitorIntake.__new__(CompetitorIntake)
    svc._companies = MagicMock()
    svc._cfg = MagicMock()
    svc._questions = MagicMock()
    return svc


# ── nothing in this module may invent a competitor ────────────────────────────

def test_the_module_carries_no_way_to_find_a_competitor_itself():
    """A search or a model-picked rival must not creep back in as a 'helpful default'."""
    import inspect

    src = inspect.getsource(ci)
    assert "ContextualSearch" not in src
    assert "tavily" not in src.lower()
    assert not hasattr(CompetitorIntake, "discover")


# ── the ask ───────────────────────────────────────────────────────────────────

def test_a_company_with_rivals_on_file_is_not_asked():
    svc = _svc()
    svc._cfg.get.return_value = {"competitors": ["Mindra"]}
    out = svc.ask_for_competitors("c1")
    assert out["asked"] is False and "on file" in out["reason"]
    assert not svc._questions.ask.called


def test_asking_twice_is_impossible_rather_than_merely_unlikely():
    """The repository returns None on the unique-index conflict - that is the state we
    want, not a failure to report."""
    svc = _svc()
    svc._cfg.get.return_value = {}
    svc._questions.ask.return_value = None
    out = svc.ask_for_competitors("c1")
    assert out["asked"] is False and out["reason"] == "already asked"


def test_the_question_is_recorded_against_the_company_so_it_survives_the_session():
    svc = _svc()
    svc._cfg.get.return_value = {}
    svc._questions.ask.return_value = {"id": "q1"}
    assert svc.ask_for_competitors("c1")["asked"] is True
    kwargs = svc._questions.ask.call_args.kwargs
    assert kwargs["subject_kind"] == ci.SUBJECT_KIND
    assert kwargs["subject_id"] == "c1"


def test_the_sweep_only_asks_and_closes_itself():
    svc = _svc()
    svc._companies.get_all.return_value = [{"id": "c1"}, {"id": "c2"}, {}]
    with patch.object(CompetitorIntake, "ask_for_competitors",
                      side_effect=[{"asked": True}, {"asked": False}]) as ask:
        totals = svc.run_for_all_companies()
    assert totals == {"asked": 1, "skipped": 1}
    assert ask.call_count == 2


# ── the answer ────────────────────────────────────────────────────────────────

def test_a_reply_naming_nobody_records_nobody():
    """'no idea honestly' must not become a competitor called 'no idea honestly' - and
    must not quietly trigger us to go and pick some instead."""
    with patch("app.agents.intent_router.IntentRouter._llm_json",
               return_value={"competitors": []}):
        out = _svc().record_from_answer("c1", "no idea honestly")
    assert out["recorded"] == 0


def test_a_reply_with_names_records_and_researches_only_the_new_ones():
    svc = _svc()
    svc._cfg.get.return_value = {"competitors": ["Mindra"]}
    with patch("app.agents.intent_router.IntentRouter._llm_json",
               return_value={"competitors": ["Mindra", "Paperline"]}), \
         patch("threading.Thread") as thread:
        out = svc.record_from_answer("c1", "we lose to Mindra and Paperline")
    svc._cfg.upsert.assert_called_once()
    assert svc._cfg.upsert.call_args[0][1]["competitors"] == ["Mindra", "Paperline"]
    assert thread.call_args.kwargs["args"][1] == ["Paperline"]
    assert out["recorded"] == 2


def test_names_are_deduped_and_capped():
    svc = _svc()
    svc._cfg.get.return_value = {}
    many = [f"Rival {i}" for i in range(8)] + ["Rival 0"]
    with patch("app.agents.intent_router.IntentRouter._llm_json",
               return_value={"competitors": many}), \
         patch("threading.Thread"):
        out = svc.record_from_answer("c1", "lots of them")
    assert out["recorded"] == ci.MAX_COMPETITORS
    assert len(set(out["names"])) == ci.MAX_COMPETITORS


def test_a_broken_extraction_records_nothing():
    with patch("app.agents.intent_router.IntentRouter._llm_json",
               side_effect=RuntimeError("model down")):
        assert _svc().record_from_answer("c1", "Mindra")["recorded"] == 0


def test_an_empty_competitor_list_is_stated_in_the_prompt_not_left_silent():
    """Silence read as "not mentioned" rather than "none": asked who our competitors were
    with an empty list, Alex returned a five-row table of "Competitor A" through
    "Competitor E" with strengths and weaknesses - placeholders formatted as findings."""
    from app.agents.ceo.agent import build_system_prompt

    company = {"name": "Nucleo", "website": "https://nucleo.com"}
    empty = build_system_prompt(company, [], [], search_config={})
    assert "Competitors: NONE on file" in empty
    # And the rule that says what to do about it - the profile line alone leaves the model
    # to decide whether an empty list is worth filling in.
    assert "NEVER write a placeholder rival" in empty

    filled = build_system_prompt(company, [], [], search_config={"competitors": ["Mindra"]})
    assert "Competitors: Mindra" in filled
    assert "Competitors: NONE on file" not in filled


def test_nothing_new_means_no_research_thread():
    svc = _svc()
    svc._cfg.get.return_value = {"competitors": ["Mindra"]}
    with patch("threading.Thread") as thread:
        svc.record("c1", ["mindra"])
    assert not thread.called
