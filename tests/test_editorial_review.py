import pytest

from app.services.content.editorial_review import constraints, review_copy


def run(responses, text="The shop checks chairs.", **kwargs):
    calls = []
    answers = iter(responses)

    def complete(system, user, **options):
        calls.append((system, user))
        return next(answers)

    return review_copy(text, request="Draft only.", sources="The shop checks chairs.",
                       complete=complete, **kwargs), calls


CLEAN = {"blocks": [{"n": 1, "supported": True, "issues": []}], "brief_issues": []}
BAD = {"blocks": [{"n": 1, "supported": False, "issues": ["Overnight repair is unsupported."]}], "brief_issues": []}


@pytest.mark.parametrize("answer", [{}, {"blocks": []},
    {"blocks": [{"n": 1, "supported": "true", "issues": []}], "brief_issues": []},
    {"blocks": [{"n": 2, "supported": True, "issues": []}], "brief_issues": []}])
def test_incomplete_review_never_passes(answer):
    result, _ = run([answer])
    assert result.status == "unavailable"


def test_corrected_copy_is_audited_before_acceptance():
    result, calls = run([BAD, {"content": "The shop checks chairs."}, CLEAN],
                        text="The shop repairs chairs overnight.")
    assert result.status == "reviewed"
    assert result.rounds == 1
    assert "overnight" not in result.text
    assert len(calls) == 3
    assert "[1] The shop checks chairs." in calls[-1][1]


def test_unreviewed_edit_cannot_claim_success():
    result, _ = run([BAD, {"content": "A new claim."}, {}])
    assert result.status == "unavailable"
    assert result.text == "The shop checks chairs."


def test_loop_is_bounded_and_reports_remaining_issues():
    result, calls = run([BAD, {"content": "Still unsupported."}, BAD], max_edits=1)
    assert result.status == "needs_revision" and result.issues
    assert len(calls) == 3


def test_duplicate_verdicts_cannot_hide_an_unread_paragraph():
    answer = {"blocks": CLEAN["blocks"] * 2, "brief_issues": []}
    result, _ = run([answer], text="First paragraph.\n\nSecond paragraph.")
    assert result.status == "unavailable"


def test_structure_length_and_ending_are_checked_in_code():
    issues = constraints("# Draft\n\nToo short.",
                         "One paragraph of 60 to 80 words. End exactly: Send a photo.")
    assert len(issues) == 3
    assert constraints("## One\n\nCopy.", "Use three useful section headings.")


def test_clean_review_does_not_require_a_rewrite():
    result, calls = run([CLEAN])
    assert result.status == "reviewed" and result.rounds == 0 and len(calls) == 1


def test_writer_remeasures_final_copy_and_invalidates_earlier_checks(monkeypatch):
    from types import SimpleNamespace
    from app.agents.marketing.content_writer import ContentWriter
    from app.services.content.editorial_review import EditorialResult

    seen = []
    def review(text, **kwargs):
        assert "Unsupported old draft" not in kwargs["sources"]
        return EditorialResult("The shop checks chairs.", "reviewed", (), 1)

    monkeypatch.setattr("app.services.content.editorial_review.review_copy", review)
    writer = ContentWriter.__new__(ContentWriter)
    writer._job = SimpleNamespace(request="Draft only.", earlier_requests=[])
    writer._quality = SimpleNamespace(measure_final=lambda text: seen.append(text) or {"ai_score_after": 55})
    report = writer._finalize_content({"final": "Unsupported old draft", "passed": True,
                                      "grammar_verified": True, "meaning_verified": True},
                                     sources="The shop checks chairs.")
    assert seen == [report["final"]]
    assert report["editorial_status"] == "reviewed"
    assert report["fabrication_clean"] is True
    assert report["grammar_verified"] is False and report["passed"] is False


def test_saved_document_contains_the_final_reviewed_copy(monkeypatch):
    from types import SimpleNamespace
    from app.agents.marketing.content_writer import ContentWriter
    from app.services.content.editorial_review import EditorialResult

    writer = ContentWriter.__new__(ContentWriter)
    writer.company_id = "qa"
    writer.node = {"role": "content_writer", "department_id": None}
    writer._job = SimpleNamespace(request="Write the article.", earlier_requests=[])
    original = "The shop checks chairs. " * 15
    corrected = "The shop checks chairs before discussing a repair. " * 8
    writer._quality = SimpleNamespace(
        polish=lambda *a: {"final": original, "passed": False},
        measure_final=lambda text: {"ai_score_verified": False, "ai_score_after": None})
    stored = []
    writer._files = SimpleNamespace(write_doc=lambda *a, **kw: stored.append(kw) or {})
    writer._keep = lambda *a: None
    monkeypatch.setattr(writer, "_strip_unsourced_claims", lambda text, sources: (text, []))
    for name in ("_editor_pass", "_style_pass", "_predictability_pass"):
        monkeypatch.setattr(writer, name, lambda text, *a: text)
    monkeypatch.setattr("app.services.content.editorial_review.review_copy", lambda *a, **kw:
                        EditorialResult(corrected, "reviewed", (), 1))
    report = writer._humanize_publish("Chair repair", original, sources="The shop checks chairs.")
    assert stored[0]["markdown"] == report["final"] == corrected
