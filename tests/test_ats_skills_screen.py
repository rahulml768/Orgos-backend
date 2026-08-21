"""ATS skills checklist: per-role must/nice matching, never a static domain list."""

from app.services.hiring.ats_skills_screen import (
    ats_reject_notes,
    ats_verdict,
    match_skills,
    normalize_skills,
    parse_screening_skills_blob,
)


def test_normalize_reads_screening_skills_and_legacy_lists():
    structured = normalize_skills({
        "screening_skills": {
            "must": [{"label": "PostgreSQL", "aliases": ["Postgres"]}],
            "nice": ["Redis"],
        }
    })
    assert structured["must"][0]["label"] == "PostgreSQL"
    assert "Postgres" in structured["must"][0]["aliases"]
    assert structured["nice"][0]["label"] == "Redis"

    legacy = normalize_skills({"must_haves": ["Python"], "nice_to_haves": ["Docker"]})
    assert [s["label"] for s in legacy["must"]] == ["Python"]
    assert [s["label"] for s in legacy["nice"]] == ["Docker"]


def test_no_must_haves_skips_the_ats_gate():
    out = ats_verdict("years of SEO and GA4", {"mission": "grow traffic"},
                      use_llm_adjacent=False)
    assert out["skipped"] is True
    assert out["passed"] is True
    assert out["missed_must"] == []


def test_aliases_and_case_match():
    """Aliases come from the ROLE now, not from a shared synonym table.

    The table that used to make "GA4" match "Google Analytics" for everyone was removed:
    it asserted relationships that only hold in some roles and knew nothing about any
    domain nobody had typed into it. A role that wants the alias declares it, and that
    declaration travels with the requisition it is true for.
    """
    skills = normalize_skills({
        "must_haves": [{"label": "Google Analytics", "aliases": ["GA4"]}, "Python"],
        "nice_to_haves": ["Ahrefs"],
    })
    hit = match_skills("Built dashboards in GA4 and wrote python services.", skills)
    assert hit["matched_must"] == ["Google Analytics", "Python"]
    assert hit["missed_must"] == []
    assert hit["missed_nice"] == ["Ahrefs"]


def test_nestjs_is_escalated_to_the_llm_rather_than_assumed():
    """NestJS covering Node.js is a judgement about THIS résumé, not a spelling fact.

    This test used to assert the opposite - that the synonym table cleared it with no
    model involved. That table is gone, so with the adjacency pass switched off the
    requirement is correctly reported as missed and handed on. The LLM pass credits it
    in production, with a reason attached that a recruiter can overrule.
    """
    out = ats_verdict(
        "3 years NestJS and Express APIs, TypeScript, MongoDB.",
        {"must_haves": ["Node.js", "TypeScript"], "nice_to_haves": ["GraphQL"]},
        role_title="Node.js Developer",
        use_llm_adjacent=False,
    )
    assert "TypeScript" in out["matched_must"]
    assert out["missed_must"] == ["Node.js"]
    assert out["passed"] is False
    assert "GraphQL" in out["missed_nice"]


def test_a_role_that_declares_the_alias_still_matches_deterministically():
    """The escape hatch: a role that knows its own field states the alias and gets an
    exact, model-free match - the same answer the old table gave, scoped to the role
    it is actually true for."""
    out = ats_verdict(
        "3 years NestJS and Express APIs, TypeScript, MongoDB.",
        {"must_haves": [{"label": "Node.js", "aliases": ["NestJS", "Express"]}, "TypeScript"]},
        role_title="Node.js Developer",
        use_llm_adjacent=False,
    )
    assert out["passed"] is True
    assert "Node.js" in out["matched_must"]


def test_missing_must_fails_verdict():
    spec = {
        "screening_skills": {
            "must": [{"label": "Kubernetes"}, {"label": "Terraform"}],
            "nice": [{"label": "Helm"}],
        }
    }
    out = ats_verdict("I know docker and some terraform on AWS.", spec,
                      use_llm_adjacent=False)
    assert out["skipped"] is False
    assert out["passed"] is False
    assert "Kubernetes" in out["missed_must"]
    assert "Terraform" in out["matched_must"]
    notes = ats_reject_notes(out)
    assert "Kubernetes" in notes and "FAIL" in notes
    assert "✗" in out["explanation"]["summary"] or "Missing" in out["explanation"]["summary"]


def test_all_must_partial_nice_passes():
    spec = {"must_haves": ["SQL", "Python"], "nice_to_haves": ["Spark", "Airflow"]}
    out = ats_verdict("Strong python and SQL; dabbled in spark.", spec,
                      use_llm_adjacent=False)
    assert out["passed"] is True
    assert out["missed_must"] == []
    assert "Spark" in out["matched_nice"]
    assert "Airflow" in out["missed_nice"]
    assert out["nice_hit_rate"] == 0.5


def test_llm_adjacent_covers_related_stack(monkeypatch):
    from app.services.hiring import ats_skills_screen as mod

    def fake_cover(evidence, missed, *, role_title=""):
        assert missed == ["Server-side JavaScript"]
        return {"Server-side JavaScript": "NestJS + Express on résumé"}

    monkeypatch.setattr(mod, "llm_adjacent_covers", fake_cover)
    # Label has no synonym entry, so only the LLM adjacent pass can clear it.
    out = ats_verdict(
        "Built APIs with NestJS and Express for 4 years.",
        {"must_haves": ["Server-side JavaScript"]},
        role_title="Node.js Developer",
        use_llm_adjacent=True,
    )
    assert out["passed"] is True
    assert "Server-side JavaScript" in out["matched_must"]
    assert out["adjacent_must"]["Server-side JavaScript"].startswith("NestJS")


def test_parse_screening_skills_from_llm_json():
    raw = '''
    Here you go:
    {"must":[{"label":"On-site sales","aliases":["field sales"]}],
     "nice":[{"label":"Salesforce","aliases":["SFDC"]}]}
    '''
    parsed = parse_screening_skills_blob(raw)
    assert parsed["must"][0]["label"] == "On-site sales"
    assert parsed["nice"][0]["aliases"] == ["SFDC"]


def test_flexible_policy_passes_at_80_percent():
    from app.services.hiring.ats_skills_screen import resolve_ats_policy
    # 4 musts, 3 matched → 75% fails at 80; 4/5 = 80% passes
    out = ats_verdict(
        "Python SQL Redis experience building APIs.",
        {"must_haves": ["Python", "SQL", "Redis", "Kubernetes", "Docker"]},
        use_llm_adjacent=False,
        policy={"strict": False, "minimum_must_match": 60},
    )
    assert out["must_matched_count"] == 3
    assert out["passed"] is True
    assert out["missed_must"]  # still listed for the recruiter
    assert "✗" in out["explanation"]["summary"]
    assert "✓" in out["explanation"]["summary"]

    strict = ats_verdict(
        "Python SQL Redis experience building APIs.",
        {"must_haves": ["Python", "SQL", "Redis", "Kubernetes", "Docker"]},
        use_llm_adjacent=False,
        policy={"strict": True, "minimum_must_match": 100},
    )
    assert strict["passed"] is False


def test_resolve_ats_policy_from_company_and_role():
    from app.services.hiring.ats_skills_screen import resolve_ats_policy
    company = resolve_ats_policy(None, {"ats_strict": False, "ats_minimum_must_match": 80})
    assert company == {"strict": False, "minimum_must_match": 80.0}
    role_wins = resolve_ats_policy(
        {"ats_policy": {"strict": True}},
        {"ats_strict": False, "ats_minimum_must_match": 80},
    )
    assert role_wins["strict"] is True
    assert role_wins["minimum_must_match"] == 100.0


def test_explanation_lists_what_matched_and_what_did_not():
    """The summary is what a recruiter reads, so both halves have to be in it - a
    checklist that only prints its hits reads like a pass."""
    out = ats_verdict(
        "3 years NestJS and Express APIs, TypeScript.",
        {"must_haves": [{"label": "Node.js", "aliases": ["NestJS"]}, "TypeScript", "Redis"]},
        use_llm_adjacent=False,
    )
    summary = out["explanation"]["summary"]
    assert "Matched:" in summary
    assert "✓ Node.js" in summary and "✓ TypeScript" in summary
    assert "Missing:" in summary and "✗ Redis" in summary
    assert out["passed"] is False
