"""Long copy is scored in sections - and one bad section cannot hide inside the average."""

import pytest

from app.services.content import ai_detector
from app.services.content.ai_detector import (
    MAX_SECTIONS, MIN_SECTION_CHARS, SECTION_CHARS, split_sections,
)
from app.services.content.content_quality import AI_MAXIMUM, ContentQuality, MeaningCheck, Rewrite


def _paragraph(n: int, words: int = 120) -> str:
    return " ".join(f"word{n}_{i}" for i in range(words)) + "."


def _article(paragraphs: int, words: int = 120) -> str:
    return "\n\n".join(_paragraph(n, words) for n in range(paragraphs))


@pytest.fixture
def provider(monkeypatch):
    """A fake detector: scores each request by a marker in the text, records every call."""
    calls: list[str] = []
    scores: dict[str, int] = {}

    def fake(text: str) -> int:
        calls.append(text)
        for marker, score in scores.items():
            if marker in text:
                return score
        return 10

    monkeypatch.setattr(ai_detector, "AI_DETECTOR_PROVIDER", "fake")
    monkeypatch.setattr(ai_detector, "AI_DETECTOR_API_KEY", "test-key")
    monkeypatch.setitem(ai_detector._PROVIDERS, "fake", fake)
    return calls, scores


# ── Cutting ──────────────────────────────────────────────────────────────────


def test_short_copy_is_one_section_untouched():
    text = "A short LinkedIn post about repair shops."
    assert split_sections(text) == [text]


def test_long_copy_is_cut_at_paragraphs_and_loses_nothing():
    text = _article(40)                       # ~30,000 chars, well over one request
    sections = split_sections(text)
    assert len(sections) > 1
    assert all(len(s) <= SECTION_CHARS for s in sections)
    # Every paragraph lands whole in exactly one section - none cut, none dropped.
    paragraphs = text.split("\n\n")
    rejoined = "\n\n".join(sections).split("\n\n")
    assert rejoined == paragraphs


def test_oversized_paragraph_splits_between_sentences_not_inside_them():
    sentence = " ".join(["filler"] * 30) + "."
    giant = " ".join([sentence] * 60)          # one paragraph, far over the limit
    sections = split_sections(giant)
    assert len(sections) > 1
    assert all(len(s) <= SECTION_CHARS for s in sections)
    assert all(s.endswith(".") for s in sections)


def test_tiny_trailing_piece_is_folded_into_the_section_before():
    body = _article(1, words=int(SECTION_CHARS / 12))  # nearly fills one section
    tail = "A short closing line."
    sections = split_sections(f"{body}\n\n{tail}", limit=len(body) + 200)
    assert len(sections) == 1
    assert sections[0].endswith(tail)
    assert len(tail) < MIN_SECTION_CHARS


# ── Scoring ──────────────────────────────────────────────────────────────────


def test_long_copy_is_scored_instead_of_refused(provider):
    calls, _ = provider
    result = ai_detector.detect_ai_breakdown(_article(40))
    assert len(result["sections"]) == len(calls) > 1
    assert result["score"] == 10


def test_average_is_weighted_by_length_and_worst_section_is_kept(provider):
    calls, scores = provider
    text = _article(40)
    sections = split_sections(text)
    scores["word39_"] = 90                    # a marker only the last section contains
    result = ai_detector.detect_ai_breakdown(text)

    sizes = [len(s) for s in sections]
    expected = round(sum((90 if "word39_" in s else 10) * len(s) for s in sections) / sum(sizes))
    assert result["score"] == expected
    assert result["worst"] == 90
    assert result["score"] < 90               # the average alone would have hidden it


def test_a_failing_section_fails_the_whole_document(provider, monkeypatch):
    def flaky(text: str) -> int:
        raise RuntimeError("detector down")

    monkeypatch.setitem(ai_detector._PROVIDERS, "fake", flaky)
    with pytest.raises(RuntimeError):
        ai_detector.detect_ai_breakdown(_article(40))


def test_one_dropped_request_is_retried(provider, monkeypatch):
    attempts = {"n": 0}

    def once_flaky(text: str) -> int:
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("blip")
        return 20

    monkeypatch.setitem(ai_detector._PROVIDERS, "fake", once_flaky)
    assert ai_detector.detect_ai_breakdown("Short copy.")["score"] == 20


def test_copy_too_long_to_scan_fully_is_not_scored_in_part(provider):
    huge = _article(MAX_SECTIONS * 12)
    with pytest.raises(ValueError, match="section"):
        ai_detector.detect_ai_breakdown(huge)


def test_integer_api_still_works_for_simple_callers(provider):
    assert ai_detector.detect_ai_score("Short copy.") == 10


# ── The gate ─────────────────────────────────────────────────────────────────


def _quality(detector) -> ContentQuality:
    q = ContentQuality.__new__(ContentQuality)
    q._detector = detector
    q._score_verified = False
    q._humanizer_used = "llm_prompt"
    return q


def test_one_bad_section_fails_the_report_even_when_the_average_passes(provider):
    _, scores = provider
    text = _article(40)
    scores["word39_"] = 85
    report = _quality(ai_detector.detect_ai_score).measure_final(text)

    assert report["ai_score_verified"] is True
    assert report["ai_score_after"] <= 25      # the average says fine...
    assert report["ai_worst_section"] == 85    # ...one section says otherwise
    assert report["ai_target_met"] is False
    assert report["ai_maximum_met"] is False
    assert "85%" in report["user_note"] and "sections" in report["user_note"]


def test_clean_long_copy_passes_and_says_how_it_was_scored(provider):
    report = _quality(ai_detector.detect_ai_score).measure_final(_article(40))
    assert report["ai_target_met"] is True
    assert report["ai_sections"] > 1
    assert report["ai_worst_section"] == 10


def test_polish_keeps_rewriting_while_a_section_is_over_the_ceiling(provider, monkeypatch):
    """Round one improves the bad section but leaves it over the ceiling - the average
    may already look fine, and the gate must still go round again."""
    _, scores = provider
    original = _article(40)
    scores["word39_"] = 85                    # the original's machine-sounding section
    scores["mid39_"] = 60                     # better, still over the 30% ceiling
    better = original.replace("word39_", "mid39_")
    fixed = original.replace("word39_", "clean39_")

    q = _quality(ai_detector.detect_ai_score)
    monkeypatch.setattr(q, "grammar_check", lambda text: {"status": "verified", "corrected": text})
    monkeypatch.setattr(q, "check_meaning", lambda *a: MeaningCheck("verified", 0.95, 1))
    drafts = iter([better, fixed])
    monkeypatch.setattr(q, "humanize", lambda *a: Rewrite(next(drafts), "ok"))

    report = q.polish(original)
    assert report["humanise_rounds"] == 2
    assert report["final"] == fixed
    assert report["ai_worst_section"] <= AI_MAXIMUM
    assert report["passed"] is True


def test_polish_never_passes_while_a_section_stays_over_the_ceiling(provider, monkeypatch):
    _, scores = provider
    original = _article(40)
    scores["word39_"] = 85
    scores["mid39_"] = 60
    q = _quality(ai_detector.detect_ai_score)
    monkeypatch.setattr(q, "grammar_check", lambda text: {"status": "verified", "corrected": text})
    monkeypatch.setattr(q, "check_meaning", lambda *a: MeaningCheck("verified", 0.95, 1))
    drafts = iter([original.replace("word39_", "mid39_"), original.replace("word39_", "mid39_ ")])
    monkeypatch.setattr(q, "humanize", lambda *a: Rewrite(next(drafts), "ok"))

    report = q.polish(original)
    assert report["ai_score_after"] <= 25      # overall number meets the target...
    assert report["ai_worst_section"] == 60    # ...but one section does not
    assert report["passed"] is False


def test_simple_detectors_behave_exactly_as_before():
    """A plain callable has no sections - nothing about the old path may change."""
    report = _quality(lambda text: 24).measure_final("Final copy.")
    assert report["ai_target_met"] is True
    assert report["ai_worst_section"] is None
    assert report["ai_sections"] == 1
