"""Regression checks for validation of the delivered rewrite, without external calls."""

import pytest

from app.services.content.content_quality import ContentQuality, MeaningCheck, Rewrite


@pytest.mark.parametrize("vectors", [
    None, [], [[1.0]], [[1.0], [1.0, 0.0]],
    [[float("nan")], [1.0]], [[float("inf")], [1.0]], [["bad"], [1.0]],
])
def test_malformed_embeddings_are_unavailable(monkeypatch, vectors):
    monkeypatch.setattr("app.core.embedding_client.embed_texts", lambda texts: vectors)
    assert ContentQuality.check_meaning("Original copy.", "Edited copy.").status == "unavailable"


def quality(monkeypatch, grammar):
    q = ContentQuality.__new__(ContentQuality)
    q._detector = lambda text: 5 if "rewrite" in text else 80
    q._humanizer = None
    monkeypatch.setattr(q, "grammar_check", grammar)
    monkeypatch.setattr(q, "humanize", lambda *args: Rewrite("A rewrite with teh typo.", "ok"))
    monkeypatch.setattr(q, "check_meaning", lambda *args: MeaningCheck("verified", 0.99, 1))
    return q


def test_rewrite_grammar_is_corrected_before_delivery(monkeypatch):
    checked = []

    def grammar(text):
        checked.append(text)
        return {"status": "verified", "corrected": text.replace("teh", "the"), "issues": 1}

    report = quality(monkeypatch, grammar).polish("The original draft.")
    assert "A rewrite with teh typo." in checked
    assert report["final"] == "A rewrite with the typo."
    assert report["passed"] is True


def test_rewrite_cannot_inherit_original_grammar_verification(monkeypatch):
    def grammar(text):
        return {"status": "failed" if "rewrite" in text else "verified", "corrected": text}

    report = quality(monkeypatch, grammar).polish("The original draft.")
    assert report["grammar_verified"] is False
    assert report["passed"] is False


def test_grammar_correction_cannot_change_a_rewrite_fact(monkeypatch):
    def grammar(text):
        return {"status": "verified", "corrected": text.replace("30", "35") if "rewrite" in text else text}

    q = quality(monkeypatch, grammar)
    monkeypatch.setattr(q, "humanize", lambda *args: Rewrite("A rewrite saves 30 hours.", "ok"))
    report = q.polish("The original saves 30 hours.")
    assert report["final"] == "The original saves 30 hours."
    assert report["invariant_violations"]


def test_late_edits_invalidate_checks_even_when_detector_passes(monkeypatch):
    from app.agents.marketing.content_writer import ContentWriter
    monkeypatch.setattr(ContentWriter, "_finalize_content", lambda self, report, **kw: report)

    writer = ContentWriter.__new__(ContentWriter)
    original = "The supplied facts explain the repair process. " * 8
    final = original + "A later editorial change. [PLACEHOLDER: evidence]"
    writer._quality = quality(monkeypatch, lambda t: {"status": "verified", "corrected": t})
    writer._quality._detector = lambda text: 5
    monkeypatch.setattr(writer._quality, "polish", lambda *a: {
        "final": original, "passed": True, "humanise_rounds": 1,
        "grammar_verified": True, "meaning_verified": True})
    writer._last_sources = original
    monkeypatch.setattr(writer, "_strip_unsourced_claims", lambda text, sources: (text, []))
    monkeypatch.setattr(writer, "_editor_pass", lambda text, *args: text)
    monkeypatch.setattr(writer, "_style_pass", lambda *args: final)
    monkeypatch.setattr(writer, "_predictability_pass", lambda text, *args: text)
    report = writer._humanize_text(original)
    assert report["ai_target_met"] is True
    assert report["passed"] is False
    assert report["grammar_status"] == report["meaning_status"] == "needs_recheck"
    assert report["placeholders"] == 1
