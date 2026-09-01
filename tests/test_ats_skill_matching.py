"""Matching a role's skills against a résumé, with no vocabulary in the code.

There used to be a synonym table here, and these tests are mostly the argument for why
it went. Two properties matter now:

  * Spelling is handled structurally, so it works for a product first released tomorrow
    and for domains nobody on this team knows anything about.
  * Meaning is NOT guessed by the matcher. A relationship the text does not spell out is
    left missing for the LLM adjacency pass, which answers per candidate and records its
    reason - rather than being decided for every company at once by a dict literal.

The domain-neutral tests matter as much as the engineering ones: the previous table
knew about React and Kubernetes and nothing whatsoever about nursing or freight.
"""

import pytest

from app.services.hiring.ats_skills_screen import (
    _initialisms, ats_verdict, match_skills, normalize_skills, resolve_ats_policy,
)


def _skills(must, nice=()):
    return normalize_skills({"screening_skills": {"must": list(must), "nice": list(nice)}})


def _matched(evidence, must, nice=()):
    return match_skills(evidence, _skills(must, nice))


# ── Structure: punctuation and spacing are the same name ─────────────────────

@pytest.mark.parametrize("role_spelling,resume_spelling", [
    ("Node.js", "Worked in Node JS for four years"),
    ("node js", "Backend in Node.js"),
    ("Next.js", "built with nextjs"),
    ("C++", "strong c++ background"),
    ("Objective-C", "shipped Objective C apps"),
    ("Scikit-learn", "scikit learn and pandas"),
])
def test_the_same_name_spelled_differently_still_matches(role_spelling, resume_spelling):
    out = _matched(resume_spelling, [role_spelling])
    assert out["matched_must"] == [role_spelling]


def test_matching_is_case_and_whitespace_insensitive():
    out = _matched("PROJECT   MANAGEMENT is my background", ["Project Management"])
    assert out["matched_must"] == ["Project Management"]


# ── Structure: initialisms are derived, not listed ───────────────────────────

@pytest.mark.parametrize("label,expected", [
    ("Google Search Console", ["gsc"]),
    ("Customer Relationship Management", ["crm"]),
    ("Python", []),
    # Both readings, because both get written down by real people.
    ("Goods and Services Tax", ["gast", "gst"]),
])
def test_initialism_comes_from_the_label_itself(label, expected):
    assert _initialisms(label) == expected


def test_a_plural_initialism_still_matches_from_three_letters_up():
    out = _matched("Wrote IEPs for 30 students", ["Individualised Education Program"])
    assert out["matched_must"] == ["Individualised Education Program"]


def test_a_resume_using_the_initialism_matches_the_spelled_out_skill():
    out = _matched("Owned reporting in GSC and Looker", ["Google Search Console"])
    assert out["matched_must"] == ["Google Search Console"]


def test_short_initialism_is_not_found_inside_a_longer_word():
    """'GA' must not match 'organic' or 'gas'."""
    out = _matched("Grew organic traffic; managed gas station accounts",
                   ["Google Analytics"])
    assert out["missed_must"] == ["Google Analytics"]


# ── Safety: a skill is never found inside another word ──────────────────────

@pytest.mark.parametrize("skill,evidence", [
    # The expensive one: a front-end CV must not clear a Java requirement.
    ("Java", "Six years of JavaScript and TypeScript"),
    ("R", "Ran the recruiting function"),
    ("Go", "Good at goal setting"),
    ("SEO", "Worked on seoul market entry"),
])
def test_a_skill_is_not_matched_inside_a_longer_word(skill, evidence):
    assert _matched(evidence, [skill])["missed_must"] == [skill]


def test_trailing_punctuation_in_the_skill_stays_literal():
    """'C++' must not be satisfied by a bare 'C' - the ++ is part of the name."""
    assert _matched("Wrote C and Python", ["C++"])["missed_must"] == ["C++"]
    assert _matched("Wrote C++ daemons", ["C++"])["matched_must"] == ["C++"]


def test_a_digit_may_be_separated_from_its_letters():
    out = _matched("Reporting in GA 4 since the migration", ["GA4"])
    assert out["matched_must"] == ["GA4"]


# ── Domain neutrality: no field is privileged ────────────────────────────────

@pytest.mark.parametrize("skill,evidence", [
    ("Advanced Cardiac Life Support", "Certified in ACLS since 2019"),
    ("Goods and Services Tax", "Filed GST returns monthly"),
    ("Individualised Education Program", "Wrote IEPs for 30 students"),
    ("Heating Ventilation and Air Conditioning", "Ten years of HVAC installs"),
])
def test_fields_the_old_synonym_table_never_heard_of_work_the_same(skill, evidence):
    out = _matched(evidence, [skill])
    assert out["matched_must"] == [skill]


# ── Meaning is escalated, not assumed ────────────────────────────────────────

def test_a_related_but_differently_named_skill_is_left_for_the_llm_pass():
    """NestJS covering Node.js is a judgement about this résumé. The matcher must not
    make it silently - it reports the miss so the adjacency pass can answer with a
    reason a recruiter can overrule."""
    out = _matched("Built services with NestJS and Express", ["Node.js"])
    assert out["missed_must"] == ["Node.js"]


def test_the_role_can_supply_its_own_aliases_and_they_are_honoured():
    """The role knows its field better than any shared table could."""
    out = _matched("Five years on GA4 dashboards",
                   [{"label": "Google Analytics", "aliases": ["GA4", "Universal Analytics"]}])
    assert out["matched_must"] == ["Google Analytics"]


def test_nice_to_haves_are_matched_the_same_way_but_kept_separate():
    out = _matched("Python and GraphQL", ["Python"], ["GraphQL", "Terraform"])
    assert out["matched_must"] == ["Python"]
    assert out["matched_nice"] == ["GraphQL"]
    assert out["missed_nice"] == ["Terraform"]


# ── The verdict on top of it ─────────────────────────────────────────────────

def test_flexible_policy_passes_below_a_full_house():
    verdict = ats_verdict(
        "React, TypeScript and PostgreSQL",
        {"screening_skills": {"must": ["React", "TypeScript", "PostgreSQL", "Redis"]}},
        use_llm_adjacent=False,
        company_guardrails={"ats_strict": False, "ats_minimum_must_match": 70},
    )
    assert verdict["must_matched_count"] == 3
    assert round(verdict["must_match_pct"]) == 75
    assert verdict["passed"] is True


def test_a_shortened_product_name_is_a_miss_for_the_matcher_not_a_guess():
    """"Postgres" for "PostgreSQL" is a naming convention, not a spelling variant, and
    the matcher cannot tell it apart from the trap next door: "Java" is a prefix of
    "JavaScript" and they are different skills. Both are left to the adjacency pass,
    which is allowed to have an opinion and has to give a reason for it."""
    out = _matched("Six years of Postgres administration", ["PostgreSQL"])
    assert out["missed_must"] == ["PostgreSQL"]

    trap = _matched("Front-end work in JavaScript", ["Java"])
    assert trap["missed_must"] == ["Java"]


def test_strict_policy_fails_on_a_single_gap():
    verdict = ats_verdict(
        "React and TypeScript",
        {"screening_skills": {"must": ["React", "TypeScript", "Redis"]}},
        use_llm_adjacent=False,
    )
    assert verdict["passed"] is False
    assert verdict["missed_must"] == ["Redis"]


def test_a_role_with_no_checklist_is_skipped_rather_than_scored_zero():
    verdict = ats_verdict("anything at all", {"screening_skills": {"must": []}},
                          use_llm_adjacent=False)
    assert verdict["skipped"] is True
    assert verdict["passed"] is True
    assert verdict["must_match_pct"] is None


def test_role_policy_overrides_the_company_default():
    policy = resolve_ats_policy({"ats_policy": {"strict": False, "minimum_must_match": 50}},
                                {"ats_strict": True})
    assert policy["strict"] is False
    assert policy["minimum_must_match"] == 50
