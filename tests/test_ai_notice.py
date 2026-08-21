"""The notice an applicant is shown before an automated tool screens them.

Local Law 144 asks for the job qualifications the tool assesses - not "your skills and
experience", but the actual ones. That is the only part of this a boilerplate paragraph
cannot do, and it is the part tested hardest here.

The other half is restraint in the opposite direction: the notice must not publish the
pass threshold. What is assessed is the applicant's business; where the line sits is a
recipe for writing a résumé that clears it, and the law does not ask for it.

Every promise in the notice is also a claim about the rest of the codebase. If the screen
ever starts rejecting people on its own, the sentence saying it does not becomes the
company's problem - so that sentence is pinned by a test.
"""

from app.services.content.ai_notice_service import NOTICE_VERSION, notice_for_role, notice_text


def _req(**over):
    return {
        "title": "Backend Engineer",
        "role_spec": {
            "screening_skills": {
                "must": ["Node.js", "PostgreSQL", "Redis"],
                "nice": ["Kubernetes"],
            },
            "ats_policy": {"strict": False, "minimum_must_match": 60},
        },
        **over,
    }


# ── It names the real criteria ───────────────────────────────────────────────

def test_the_notice_lists_the_skills_this_role_is_actually_screened_on():
    notice = notice_for_role(_req(), company_name="Zavorik")
    assert notice["assessed_skills"] == ["Node.js", "PostgreSQL", "Redis"]
    for skill in ("Node.js", "PostgreSQL", "Redis"):
        assert skill in notice["what_it_assesses"]


def test_helpful_extras_are_named_separately_from_requirements():
    notice = notice_for_role(_req())
    assert notice["helpful_skills"] == ["Kubernetes"]
    assert "helpful extras" in notice["what_it_assesses"]


def test_a_role_with_no_checklist_says_that_rather_than_inventing_one():
    notice = notice_for_role({"title": "Chief of Staff", "role_spec": {}})
    assert notice["assessed_skills"] == []
    assert "no fixed skills checklist" in notice["what_it_assesses"]


def test_the_company_is_named_in_the_summary():
    assert "Zavorik" in notice_for_role(_req(), company_name="Zavorik")["summary"]


def test_an_unnamed_company_still_produces_a_readable_notice():
    assert notice_for_role(_req())["summary"].startswith("This employer")


# ── What it must not say ─────────────────────────────────────────────────────

def test_the_pass_threshold_is_never_published():
    """Telling applicants that 60% of must-haves clears the gate tells them exactly what
    to claim. The law asks what is assessed, not where the line is."""
    notice = notice_for_role(_req())
    blob = notice_text(notice)
    assert "60" not in blob
    assert "minimum_must_match" not in blob
    assert "threshold" not in blob.lower()


# ── The promises it makes ────────────────────────────────────────────────────

def test_it_discloses_that_the_checklist_can_end_an_application():
    """The notice has to match the code, and the code rejects on a must-have miss.

    An earlier version of this notice claimed no software could end an application by
    itself. That was written from the AI screen - which does hold a person for a
    recruiter - and missed the checklist that runs before it and rejects outright. A
    disclosure that understates the automation is the one document an applicant would be
    shown if they ever asked how they were treated, so this test pins the true version.
    """
    notice = notice_for_role(_req())
    checklist = next(s for s in notice["how_it_works"] if "checklist" in s["title"].lower())
    assert "end an application" in checklist["title"]
    assert "without a person reading it" in checklist["detail"]
    assert "filter an application out automatically" in notice["summary"]


def test_it_still_states_the_model_cannot_reject_a_person_alone():
    """True of the AI screen, which holds a failing human for a recruiter. Kept separate
    from the checklist so the two are not read as one safeguard."""
    notice = notice_for_role(_req())
    human = next(s for s in notice["how_it_works"] if "person decides" in s["title"].lower())
    assert "does not reject you" in human["detail"]
    assert "only automatic step that can" in human["detail"]


def test_it_separates_arithmetic_from_the_models_judgement():
    """Asserted on the substance rather than the headings: the checklist step has to
    describe a repeatable count, and the model step has to be named as a model."""
    steps = notice_for_role(_req())["how_it_works"]
    checklist = next(s for s in steps if "checklist" in s["title"].lower())
    assert "gives the same answer" in checklist["detail"]
    assert any("language model" in s["title"].lower() for s in steps)


def test_it_promises_equal_opportunity_answers_are_never_shown_to_the_tool():
    """True because the answers live in their own table, joined only by the auditor."""
    excluded = " ".join(notice_for_role(_req())["data_not_used"])
    assert "never shown to the screening tool" in excluded


def test_the_three_rights_are_offered():
    rights = " ".join(r["title"] for r in notice_for_role(_req())["your_rights"]).lower()
    assert "human" in rights          # alternative process
    assert "why" in rights            # explanation
    assert "deleted" in rights        # erasure


def test_an_adjustment_can_be_requested():
    assert "adjustment" in notice_for_role(_req())["accommodation"]


# ── Form ─────────────────────────────────────────────────────────────────────

def test_the_notice_is_versioned_so_a_company_can_show_what_was_live():
    assert notice_for_role(_req())["version"] == NOTICE_VERSION


def test_the_plain_text_rendering_carries_every_section():
    blob = notice_text(notice_for_role(_req(), company_name="Zavorik"))
    for heading in ("How it works", "What is used", "What is not used", "Your rights"):
        assert heading in blob
    assert "Node.js" in blob
