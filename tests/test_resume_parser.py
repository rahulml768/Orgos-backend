"""Turning résumé text into fields you can filter on.

Only the deterministic half is tested here, and that is the point of the split: dates and
date arithmetic are the same in every domain, need no model, and must not change their
answer between two runs on the same file. The named fields come from one LLM call and are
exercised through the shape guards below rather than by asserting what a model said.

The number that carries the most risk is total experience. Summing each job's length
double-counts anyone who held two roles at once - a contractor, a founder with a day job -
and quietly inflates a career by years, in the direction that helps the candidate. Two
tests exist purely to hold that line.
"""

from datetime import datetime, timezone

import pytest

from app.services.hiring.resume_parser import (
    date_ranges, parse_resume, total_experience_years,
)

_YEAR_NOW = datetime.now(timezone.utc).year

_CV = """
Ritu Mittal
Senior Marketing Analyst · Chandigarh
ritu@example.com

EXPERIENCE
Acme Ltd — Marketing Analyst, 2019 - 2022
Ran lifecycle campaigns and owned the reporting stack for a 40-person SaaS company.

Globex — Junior Analyst, 2017 to 2019
Built dashboards and maintained the weekly funnel report for the growth team.

EDUCATION
B.Com, Panjab University, 2017
"""


# ── Dates ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,expected", [
    ("Acme, 2019 - 2022", [(2019, 2022)]),
    ("Acme, 2019 – 2022", [(2019, 2022)]),          # en dash
    ("Acme, 2017 to 2019", [(2017, 2019)]),
    ("Acme, 2021 - present", [(2021, None)]),
    ("Acme, 2021 - Current", [(2021, None)]),
])
def test_employment_ranges_are_read_out_of_the_text(text, expected):
    assert date_ranges(text) == expected


def test_a_role_they_still_hold_has_no_end_rather_than_this_year():
    """"Works there now" and "left this year" are different facts about a person, and
    filling the end in would erase the difference."""
    assert date_ranges("Acme, 2021 - present")[0][1] is None


def test_a_phone_number_or_postcode_is_not_a_date_range():
    assert date_ranges("Call +91 98765 43210, PIN 160055") == []


def test_a_reversed_or_impossible_range_is_discarded():
    assert date_ranges("Acme, 2022 - 2019") == []
    assert date_ranges(f"Acme, 2019 - {_YEAR_NOW + 5}") == []


# ── Total experience ─────────────────────────────────────────────────────────

def test_consecutive_jobs_add_up():
    assert total_experience_years([(2017, 2019), (2019, 2022)]) == 5.0


def test_overlapping_jobs_are_counted_once():
    """A contractor with two clients at once has not worked twice as many years."""
    assert total_experience_years([(2017, 2022), (2019, 2021)]) == 5.0


def test_touching_and_nested_ranges_do_not_inflate_a_career():
    assert total_experience_years([(2015, 2020), (2016, 2018), (2020, 2022)]) == 7.0


def test_a_current_role_counts_up_to_today():
    assert total_experience_years([(_YEAR_NOW - 3, None)]) == 3.0


def test_no_dates_on_the_cv_is_unknown_not_zero():
    """A résumé that never states a year says nothing about length of career, and a 0
    would filter that person out of every search with a minimum on it."""
    assert total_experience_years([]) is None


# ── The parse as a whole ─────────────────────────────────────────────────────

def test_a_document_too_short_to_be_a_resume_is_not_parsed():
    assert parse_resume("Ritu Mittal, +91 98765 43210") is None
    assert parse_resume("") is None


def test_the_deterministic_half_stands_alone_without_a_model():
    parsed = parse_resume(_CV, use_llm=False)
    assert parsed["total_experience_years"] == 5.0
    assert {(r["start"], r["end"]) for r in parsed["date_ranges"]} == {(2019, 2022), (2017, 2019)}
    assert parsed["fields_by"] == "deterministic"
    # Named fields stay empty rather than guessed when no model ran.
    assert parsed["skills"] == [] and parsed["employment_history"] == []


def test_the_result_says_which_half_produced_the_named_fields():
    """A reader has to be able to tell arithmetic from a model's reading of the page."""
    parsed = parse_resume(_CV, use_llm=False)
    assert parsed["fields_by"] == "deterministic"
    assert parsed["version"] and parsed["parsed_at"]


def test_a_failed_model_call_still_returns_the_arithmetic(monkeypatch):
    """Screening must not lose the parts that never needed a model because the model
    was rate-limited."""
    monkeypatch.setattr("app.services.hiring.resume_parser._llm_fields", lambda text: {})
    parsed = parse_resume(_CV)
    assert parsed["total_experience_years"] == 5.0
    assert parsed["skills"] == []


def test_model_output_is_capped_and_cleaned(monkeypatch):
    """A parse that returns forty employers has misread a client list; storing it would
    make the board unreadable."""
    monkeypatch.setattr(
        "app.services.hiring.resume_parser._llm_fields",
        lambda text: {
            "current_title": "x" * 500,
            "skills": ["Python", "python", "  ", "SQL"] + [f"skill{i}" for i in range(80)],
            "employment_history": [{"title": "Analyst", "employer": "Acme"}] * 40,
            "education": [{"qualification": "B.Com", "institution": "Panjab"}],
            "certifications": [], "languages": ["Hindi", "English"],
        })
    parsed = parse_resume(_CV)
    assert len(parsed["current_title"]) <= 120
    # Case-insensitive de-duplication, blanks dropped, list capped.
    assert parsed["skills"][:2] == ["Python", "SQL"]
    assert len(parsed["skills"]) <= 40
    assert len(parsed["employment_history"]) <= 12
    assert parsed["languages"] == ["Hindi", "English"]
    assert parsed["fields_by"] == "llm"


def test_rows_with_neither_a_title_nor_an_employer_are_dropped(monkeypatch):
    monkeypatch.setattr(
        "app.services.hiring.resume_parser._llm_fields",
        lambda text: {"employment_history": [{"summary": "did things"},
                                             {"title": "Analyst", "employer": "Acme"}]})
    parsed = parse_resume(_CV)
    assert len(parsed["employment_history"]) == 1
    assert parsed["employment_history"][0]["employer"] == "Acme"
