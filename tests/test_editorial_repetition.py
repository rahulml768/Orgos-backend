"""A low AI estimate is not an editorial pass: repetition is counted in code and an
edit is guarded against adding facts or losing keywords."""

from types import SimpleNamespace

from app.services.content import editorial
from app.services.content.editorial import constraints, refuse_edit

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


# The reported case: a short revision that repeats itself.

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


# The editor's suggestions: active voice, keyword use, a word limit.

def test_passive_sentences_are_found_and_active_ones_are_not():
    text = ("The debris is hauled away by the crew. The crew hauls the debris away. "
            "Permits were pulled before the job. The owner pulls the permit.")
    assert editorial.passive_sentences(text) == ["The debris is hauled away by the crew.",
                                                 "Permits were pulled before the job."]


def test_keywords_are_counted_whatever_the_case_or_hyphen():
    text = "Residential tear-down services matter. Ask about residential tear‑down services."
    assert editorial.keyword_counts(text, ["residential tear-down services"]) == {
        "residential tear-down services": 2}


def test_a_word_ceiling_sends_long_copy_back():
    issue = constraints("word " * 1500, "Write the article.", target=1200, ceiling=1380)
    assert issue and issue[0].startswith("Length is 1500 words; at most 1380")
    assert constraints("word " * 1300, "Write the article.", target=1200, ceiling=1380) == []


# An edit is guarded.

def test_an_edit_that_adds_a_fact_is_refused():
    reason = refuse_edit("The shop repairs chairs overnight.",
                         "The shop repairs chairs in 3 days.", [])
    assert "figure added: 3" in reason


def test_an_edit_that_drops_a_keyword_is_refused():
    reason = refuse_edit("Chair repair services: the shop repairs chairs overnight.",
                         "Chairs get checked by the shop before any repair is agreed.",
                         ["chair repair services"])
    assert "dropped required keywords" in reason


def test_an_edit_cut_off_mid_sentence_is_refused():
    assert "mid-sentence" in refuse_edit("The shop repairs chairs overnight.",
                                         "The shop checks chairs and then", [])


def test_a_clean_edit_is_accepted():
    assert refuse_edit("The shop repairs chairs overnight.",
                       "The shop checks each chair before a repair.", []) == ""


# Flowing sentences, not fragments.

CHOPPY = ("# Title\n\nCall first. Dr. Aminov explains the X-ray before any work starts. "
          "That matters.\n\n**Services under one roof.** Ask which treatments the office "
          "handles itself.\n\n- Crowns\n- Dental implants\n\n### What does it cost?\n\n"
          "It depends on your plan and what the exam finds.")


def test_clipped_sentences_are_found_and_page_structure_is_not():
    """Headings, list items, a bold lead-in and "Dr." are structure, not fragments."""
    assert editorial.fragments(CHOPPY) == ["Call first.", "That matters."]


def test_choppy_fragments_are_sent_back_to_be_joined(monkeypatch):
    from tests.test_draft_loop import _writer
    w, _, _ = _writer(monkeypatch, [], [{"issues": []}], {}, "")
    check = w._check_copy(CHOPPY, request="Write the blog.", sources="Dr. Aminov",
                          keywords=[], floor=None)
    assert any(b.startswith("Choppy fragments") and '"Call first."' in b
               for b in check.blocking)


def test_a_detector_rewrite_that_clips_a_sentence_is_refused():
    from app.agents.marketing.quality_gate import QualityGateMixin as Gate
    before = "The crew caps the gas line before the excavator starts on the old slab."
    after = "The crew caps the gas line. Then the digging starts on the old slab."
    clipped = "The crew caps the gas line first. Then digging. The excavator starts on the slab."
    assert Gate._rewrite_refused(before, after, []) == ""
    assert Gate._rewrite_refused(before, clipped, []) == "it breaks a sentence into a fragment"


# Reporting.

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
