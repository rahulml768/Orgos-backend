"""A low AI estimate is not an editorial pass: repetition is counted in code, the
editor's rewrite is guarded, and long drafts are audited reliably."""

from types import SimpleNamespace

from app.services.content import editorial
from app.services.content.editorial_review import EditorialResult, constraints, review_copy

REPETITIVE = (
    "Send a photo of the chair so we can give you a written estimate before any repair "
    "starts. A written estimate before any repair starts means you know what the job "
    "involves. We look at loose joints, and a written estimate before any repair starts "
    "keeps the decision yours."
)
VARIED = (
    "Send a photo of the chair and we will reply with a written estimate. You will know "
    "what the job involves before anyone picks up a clamp, and loose joints get checked "
    "when the chair arrives. The decision to go ahead stays yours."
)


def varied(i: int) -> str:
    """A sentence sharing no phrase with any other: unique words throughout."""
    return f"Plan{i} carefully{i} around{i} hazard{i} before{i} crews{i} arrive{i}."


def clean_audit(n=1):
    return {"blocks": [{"n": i, "supported": True, "issues": []} for i in range(1, n + 1)],
            "brief_issues": []}


def run(responses, text, **kwargs):
    answers, calls = iter(responses), []

    def complete(system, user, **options):
        calls.append(user)
        return next(answers)

    return review_copy(text, request="Draft only.", sources="The shop checks chairs.",
                       complete=complete, **kwargs), calls


# The reported case: the model's audit finds nothing, the copy still repeats itself.

def test_repetition_blocks_a_clean_audit():
    result, _ = run([clean_audit(), {"content": VARIED}, clean_audit()], REPETITIVE)
    assert result.status == "reviewed" and result.text == VARIED
    stuck, _ = run([clean_audit()], REPETITIVE, max_edits=0)
    assert stuck.status == "needs_revision"
    assert any(i.startswith("Repetition:") for i in stuck.issues)


def test_short_piece_repeating_a_phrase_twice_fails_and_varied_copy_passes():
    assert not editorial.review(REPETITIVE).passed
    assert editorial.review(VARIED).passed


def test_required_keywords_may_repeat():
    text = ("Lot preparation services start with clearing the brush off the site. Good lot "
            "preparation services include grading so water runs away from the pad. Ask "
            "early whether lot preparation services cover the old footings too.")
    assert editorial.review(text, keywords=["lot preparation services"]).passed
    assert not editorial.review(text).passed        # unprotected, the same phrase is flagged


def test_near_duplicate_sentences_are_found():
    text = ("Call the utility locate service before any digging starts on the lot. "
            "The crew will mark the lines. Then the demolition can be planned in order. "
            "Before any digging starts on the lot, call the utility locate service.")
    kinds = {f.kind for f in editorial.review(text).findings}
    assert "near_duplicate" in kinds


def test_a_topic_phrase_three_times_in_a_long_piece_is_advisory_only():
    body = " ".join(varied(i) for i in range(200))
    text = body + " A new driveway comes later. Plan a new driveway after grading. " \
                  "The crew shapes the base for a new driveway."
    report = editorial.review(text)
    assert report.passed
    assert any(not f.blocking and "new driveway" in f.quote for f in report.findings)


# The length floor is a floor.

def test_writer_floor_is_not_a_ceiling():
    assert constraints("word " * 1850, "Write the article.", target=1200) == []
    assert constraints("word " * 900, "Write the article.", target=1200)[0].startswith("Length is")
    explicit = constraints("word " * 1850, "Write 1200 to 1300 words.", target=1200)
    assert explicit and "required 1200" in explicit[0]


# The editor's rewrite is guarded.

BAD = {"blocks": [{"n": 1, "supported": False, "issues": ["Overnight repair is unsupported."]}],
       "brief_issues": []}


def test_an_edit_that_adds_a_fact_is_refused():
    result, _ = run([BAD, {"content": "The shop repairs chairs in 3 days."}],
                    "The shop repairs chairs overnight.")
    assert result.status == "needs_revision"
    assert result.text == "The shop repairs chairs overnight."
    assert any("refused" in i and "figure added: 3" in i for i in result.issues)


def test_an_edit_that_drops_a_keyword_is_refused():
    result, _ = run([BAD, {"content": "Chairs get checked by the shop before any repair is agreed."}],
                    "Chair repair services: the shop repairs chairs overnight.",
                    keywords=["chair repair services"])
    assert any("dropped required keywords" in i for i in result.issues)


def test_an_edit_cut_off_mid_sentence_is_refused():
    result, _ = run([BAD, {"content": "The shop checks chairs and then"}],
                    "The shop repairs chairs overnight.")
    assert any("stops mid-sentence" in i for i in result.issues)


# A long draft is audited in groups, headings skipped.

def test_long_drafts_are_audited_in_groups_without_headings():
    paras = [f"## Section {i}\n\n{varied(i)}" for i in range(30)]
    text = "\n\n".join(paras)
    result, calls = run([clean_audit(12), clean_audit(12), clean_audit(6)], text)
    assert len(calls) == 3 and result.status == "reviewed"
    assert all("[1] Plan" in c for c in calls)                        # headings not audited
    assert "return brief_issues: []" in calls[1] and "list brief_issues" in calls[0]


def test_one_incomplete_group_makes_the_review_unavailable():
    paras = [varied(i) for i in range(30)]
    result, _ = run([clean_audit(12), {}, clean_audit(6)], "\n\n".join(paras))
    assert result.status == "unavailable"


# Reporting.

def _writer(review_result):
    from app.agents.marketing.content_writer import ContentWriter
    w = ContentWriter.__new__(ContentWriter)
    w._job = SimpleNamespace(request="Write the article.", earlier_requests=[])
    w._quality = SimpleNamespace(measure_final=lambda text: {"ai_score_after": 4})
    w._review = review_result
    return w


def test_an_audit_that_did_not_run_leaves_the_fabrication_gate_result(monkeypatch):
    monkeypatch.setattr("app.services.content.editorial_review.review_copy",
                        lambda text, **kw: EditorialResult(text, "unavailable", ("x",), 0))
    report = _writer(None)._finalize_content({"final": "Copy.", "fabrication_clean": True},
                                             sources="Facts.")
    assert report["fabrication_clean"] is True and report["passed"] is False


def test_unsupported_blocks_mark_fabrication(monkeypatch):
    monkeypatch.setattr("app.services.content.editorial_review.review_copy",
                        lambda text, **kw: EditorialResult(text, "needs_revision", ("x",), 2, 2))
    report = _writer(None)._finalize_content({"final": "Copy.", "fabrication_clean": True},
                                             sources="Facts.")
    assert report["fabrication_clean"] is False


def test_low_ai_estimate_is_not_reported_as_a_quality_pass():
    from app.agents.marketing.content_writer import ContentWriter
    w = ContentWriter.__new__(ContentWriter)
    w._quality = SimpleNamespace(measure_final=lambda text: {
        "user_note": "AI detector estimate: 4% (local; AI-likeness target met).",
        "ai_score_after": 4, "ai_score_source": "local", "ai_score_verified": True,
        "ai_target_met": True})
    result = {"content": REPETITIVE, "quality": {"editorial_status": "needs_revision"}}
    reports = w._attach_final_measurements(result)
    assert "not a quality pass" in reports[0]["user_note"]
