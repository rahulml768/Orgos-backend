"""Years of experience, as the applicant typed it.

The form sends a number, but this is a public endpoint that agents and importers also
post JSON to, so the field arrives in every shape a human writes it in. The rule that
matters is the last one tested here: an unanswered question is stored as unanswered.
Recording it as zero would put "did not say" and "fresh out of school" on the same card
in the same words, and a recruiter filtering on experience would quietly drop everyone
who skipped an optional field.
"""

import pytest

from app.services.hiring.hiring_service import _parse_years


@pytest.mark.parametrize("raw,expected", [
    (5, 5.0),
    (3.8, 3.8),
    ("5", 5.0),
    ("3.8", 3.8),
    ("5 years", 5.0),
    ("5+", 5.0),
    ("about 7 years in total", 7.0),
    ("  4  ", 4.0),
])
def test_a_number_is_read_out_of_whatever_the_applicant_typed(raw, expected):
    assert _parse_years(raw) == expected


@pytest.mark.parametrize("raw", [None, "", "  ", "fresher", "n/a", "several"])
def test_no_answer_stays_no_answer_rather_than_becoming_zero(raw):
    assert _parse_years(raw) is None


@pytest.mark.parametrize("raw", [-1, "-3", 61, 200, "999 years"])
def test_impossible_career_lengths_are_dropped_not_stored(raw):
    assert _parse_years(raw) is None


def test_zero_is_a_real_answer_and_is_kept():
    """Someone with no experience yet said so, and that is not the same as silence."""
    assert _parse_years(0) == 0.0
    assert _parse_years("0") == 0.0


def test_a_boolean_is_not_a_number_of_years():
    assert _parse_years(True) is None
