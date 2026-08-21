"""How a score is explained to the person reading it.

The danger in this file is not a crash, it is a sentence that sounds authoritative and
credits the wrong thing. So most of these tests are about attribution: that arithmetic is
never described as a model's opinion, that the one place a model does touch the match
percentage is named per skill, that a score of 0 from a checklist that stopped early does
not read as "the AI thought this person was a zero", and that a field nobody ever wrote
comes back as unknown rather than as a plausible default.
"""

import pytest

from app.services.hiring.score_explainer import (
    compact_score_reason, explain_ats, explain_score, explain_screen,
)


def _ats(**over) -> dict:
    return {
        "skipped": False,
        "passed": True,
        "must_total": 4,
        "must_matched_count": 3,
        "must_match_pct": 75.0,
        "matched_must": ["Node.js", "Express", "MongoDB"],
        "missed_must": ["Redis"],
        "matched_nice": [],
        "missed_nice": ["GraphQL"],
        "adjacent_must": {},
        "policy": {"strict": False, "minimum_must_match": 70},
        "explanation": {
            "matched": [{"skill": "Node.js", "how": "exact", "via": None}],
            "missing": [{"skill": "Redis"}],
            "adjacent": [],
            "nice_matched": [],
            "nice_missing": [{"skill": "GraphQL"}],
            "summary": "Must-have match: 75% · policy min 70% · PASS",
        },
        **over,
    }


def _cand(**over) -> dict:
    return {
        "id": "cand1",
        "name": "Raman Kumar",
        "stage": "screened",
        "profile": {"resume_text": "x" * 500, "cover_note": "hi", "links": ["https://a.dev"]},
        "scorecard": {},
        **over,
    }


# ── ATS: arithmetic, and only the model's part called the model's ─────────────

def test_match_percentage_is_reported_as_arithmetic_not_judgement():
    out = explain_ats(_ats())
    assert out["value_pct"] == 75.0
    assert out["formula"] == "3 of 4 must-have skills matched = 75%"
    matching_step = out["steps"][1]["detail"].lower()
    assert "arithmetic, not judgement" in matching_step


def test_role_bar_is_stated_so_a_pass_below_100_pct_is_explainable():
    out = explain_ats(_ats())
    assert out["bar_pct"] == 70.0
    assert out["strict"] is False
    assert "70%" in out["bar_explained"]
    assert "PASS" in out["steps"][-1]["detail"]


def test_strict_role_says_every_must_have_is_required():
    out = explain_ats(_ats(policy={"strict": True, "minimum_must_match": 100},
                           passed=False, must_matched_count=3))
    assert out["bar_pct"] == 100.0
    assert "strict" in out["bar_explained"]
    assert "FAIL" in out["steps"][-1]["detail"]


def test_llm_credited_skills_are_named_one_by_one():
    """The one model call inside the checklist. Folding it in silently would make a
    deterministic number look like it had an opinion in it."""
    out = explain_ats(_ats(
        adjacent_must={"Node.js": "NestJS + Express"},
        explanation={**_ats()["explanation"],
                     "adjacent": [{"skill": "Node.js", "via": "NestJS + Express"}]}))
    step = next(s for s in out["steps"] if "Related stacks" in s["title"])
    assert "NestJS + Express → Node.js" in step["detail"]
    assert "overrule" in step["detail"]
    assert out["adjacent"] == [{"skill": "Node.js", "via": "NestJS + Express"}]


def test_checklist_with_no_adjacent_credit_never_mentions_a_model():
    out = explain_ats(_ats())
    assert all("Related stacks" not in s["title"] for s in out["steps"])
    assert out["headline"] == "Deterministic checklist"


def test_role_without_a_checklist_says_so_instead_of_scoring_zero():
    out = explain_ats({"skipped": True, "passed": True})
    assert out["ran"] is False
    assert out["value_pct"] is None
    assert "no must-have skills" in out["why"]


def test_no_checklist_ever_run_is_none_not_an_empty_score():
    assert explain_ats(None) is None
    assert explain_ats({}) is None


def test_percentage_survives_a_row_written_before_the_count_fields_existed():
    legacy = _ats()
    legacy.pop("must_total")
    legacy.pop("must_matched_count")
    out = explain_ats(legacy)
    # Counted back off the explanation rows rather than guessed.
    assert out["must_total"] == 2
    assert out["matched_count"] == 1


# ── Screen: whose opinion it is ───────────────────────────────────────────────

def test_ai_screen_names_the_evidence_it_was_allowed_to_read():
    out = explain_screen(_cand(scorecard={"screen": {"score": 7, "by": "tick",
                                                     "notes": "solid", "at": "2026-08-01"}}))
    assert out["is_machine"] is True
    assert out["by_label"] == "AI screen, run automatically"
    assert any("Résumé text" in e for e in out["evidence_used"])
    assert "Cover note" in out["evidence_used"]
    assert "1 link" in out["evidence_used"]


def test_zero_from_a_failed_checklist_says_no_model_ran():
    """The worst misreading available on this board: an ATS stop shown as an AI verdict
    of nought out of ten on a person."""
    out = explain_screen(_cand(scorecard={"screen": {"score": 0, "by": "ats",
                                                     "notes": "[ATS] missing must-haves"}}))
    assert out["is_machine"] is True
    assert out["headline"] == "No model ran"
    stopped = next(s for s in out["steps"] if "checklist" in s["title"].lower())
    assert "the screen never happened" in stopped["detail"]


def test_a_held_human_is_shown_as_still_in_the_pipeline():
    out = explain_screen(_cand(scorecard={"screen": {"score": 3, "by": "tick",
                                                     "awaiting_human": True}}))
    assert out["awaiting_human"] is True
    held = out["steps"][-1]
    assert "not rejected" in held["title"]
    assert "decision is yours" in held["detail"]


def test_resume_file_that_produced_no_text_is_not_shown_as_read():
    out = explain_screen(_cand(
        profile={"resume_file": {"name": "cv.pdf"}},
        scorecard={"screen": {"score": 0, "by": "tick"}}))
    assert out["evidence_used"] == ["Résumé file on record, but no text could be extracted from it"]


def test_unscreened_candidate_has_no_screen_section():
    assert explain_screen(_cand()) is None


# ── The whole picture ─────────────────────────────────────────────────────────

def test_headline_prefers_the_checklist_because_that_is_what_the_card_shows():
    out = explain_score(_cand(scorecard={"ats": _ats(),
                                         "screen": {"score": 8, "by": "tick"}}),
                        {"title": "Backend Engineer"})
    assert out["headline"] == {"label": "ATS match", "value": 75.0, "unit": "%",
                               "source": "checklist"}
    assert out["role"] == "Backend Engineer"


def test_headline_falls_back_to_the_ai_score_when_no_checklist_ran():
    out = explain_score(_cand(scorecard={"screen": {"score": 8, "by": "tick"}}))
    assert out["headline"]["label"] == "Screen score"
    assert out["headline"]["source"] == "ai"


def test_candidate_nobody_has_touched_is_declared_unscored():
    out = explain_score(_cand())
    assert out["headline"]["value"] is None
    assert out["ats"] is None and out["screen"] is None


def test_live_test_evidence_is_flagged_as_work_actually_run():
    out = explain_score(_cand(scorecard={"interview": {
        "score": 6, "evidence": {"test_task": "Summarise this feed"}}}))
    assert out["interview"]["live_test"] is True


@pytest.mark.parametrize("scorecard,expected_source,expected_fragment", [
    ({"ats": _ats()}, "checklist", "3 of 4 must-have skills matched"),
    ({"screen": {"by": "tick"}}, "ai", "automatic AI screen"),
    ({"screen": {"by": "owner"}}, "human", "Screened by a person"),
    ({}, None, None),
])
def test_board_card_line_attributes_the_number_correctly(
        scorecard, expected_source, expected_fragment):
    out = compact_score_reason(_cand(scorecard=scorecard))
    if expected_source is None:
        assert out is None
    else:
        assert out["source"] == expected_source
        assert expected_fragment in out["text"]


def test_board_card_line_counts_the_skills_credited_by_ai():
    out = compact_score_reason(_cand(scorecard={"ats": _ats(
        adjacent_must={"Node.js": "NestJS"})}))
    assert "1 credited via a related stack" in out["text"]
