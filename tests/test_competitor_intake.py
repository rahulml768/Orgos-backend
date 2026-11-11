"""Competitors come from the founder, or from the sourced search in marketing setup.

The rule these tests hold down: this module never finds a competitor itself - no search, no
inference, no fallback. A name reaches the company because the founder gave it, or because
`marketing_setup.discover` found that company's own site doing the same job (and then only
into an empty list, never over the founder's).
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


# ── what research found ───────────────────────────────────────────────────────

FOUND = [
    {"name": "Sintra", "url": "https://sintra.ai/", "quote": "q", "status": "proposed competitor"},
    {"name": "Lindy", "url": "https://www.lindy.ai/pricing", "quote": "q", "status": "proposed competitor"},
    {"name": "Lindy again", "url": "https://lindy.ai/", "quote": "q", "status": "proposed competitor"},
    {"name": "Jasper", "url": "https://jasper.ai", "quote": "q", "status": "proposed competitor"},
]


def test_found_competitors_fill_an_empty_list_as_domains_and_close_the_question():
    svc = _svc()
    svc._cfg.get.return_value = {"competitors": []}
    svc._questions.unanswered.return_value = [
        {"id": "q-meet", "subject_kind": "meeting"},
        {"id": "q-comp", "subject_kind": ci.SUBJECT_KIND},
    ]
    with patch.object(ci.threading, "Thread") as thread:
        fresh = svc.record_discovered("c1", FOUND)
    assert fresh == ["sintra.ai", "lindy.ai", "jasper.ai"]
    svc._cfg.upsert.assert_called_once_with("c1", {"competitors": ["sintra.ai", "lindy.ai", "jasper.ai"]})
    # Only the competitors question is closed, and the answer says where the names came from.
    svc._questions.answer.assert_called_once()
    qid, cid, text = svc._questions.answer.call_args.args
    assert (qid, cid) == ("q-comp", "c1") and "not named by the founder" in text
    assert thread.call_args.kwargs["args"] == ("c1", ["sintra.ai", "lindy.ai", "jasper.ai"])


def test_competitors_the_founder_named_are_never_replaced_by_found_ones():
    svc = _svc()
    svc._cfg.get.return_value = {"competitors": ["Mindra"]}
    with patch.object(ci.threading, "Thread") as thread:
        assert svc.record_discovered("c1", FOUND) == []
    assert not svc._cfg.upsert.called and not svc._questions.answer.called and not thread.called


def test_nothing_found_changes_nothing():
    svc = _svc()
    svc._cfg.get.return_value = {}
    with patch.object(ci.threading, "Thread") as thread:
        assert svc.record_discovered("c1", []) == []
        assert svc.record_discovered("c1", [{"name": "x", "url": ""}]) == []
    assert not svc._cfg.upsert.called and not thread.called


def test_only_the_first_three_found_are_researched():
    svc = _svc()
    svc._cfg.get.return_value = {}
    svc._questions.unanswered.return_value = []
    many = [{"name": f"c{i}", "url": f"https://c{i}.com"} for i in range(8)]
    with patch.object(ci.threading, "Thread") as thread:
        fresh = svc.record_discovered("c1", many)
    assert len(fresh) == ci.MAX_COMPETITORS
    assert thread.call_args.kwargs["args"] == ("c1", ["c0.com", "c1.com", "c2.com"])
