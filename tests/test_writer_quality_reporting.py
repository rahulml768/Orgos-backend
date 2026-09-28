from types import SimpleNamespace

import pytest

from app.services.content.content_quality import ContentQuality, MeaningCheck, Rewrite
from app.services.content import ai_detector
from app.agents.marketing.content_writer import ContentWriter
from app.agents.marketing.content_base import ContentBaseAgent
from app.agents.ceo.delegation import _carry_content_quality


def quality(detector=None):
    q = ContentQuality.__new__(ContentQuality)
    q._detector = detector
    q._score_verified = False
    q._humanizer_used = "llm_prompt"
    return q


def test_unavailable_never_exposes_heuristic_as_percentage():
    report = quality().measure_final("A short, clear draft.")
    assert report["ai_score_after"] is None
    assert report["ai_target_met"] is None
    assert "not measured" in report["user_note"]


@pytest.mark.parametrize("score,target,maximum", [(24, True, True), (28, False, True), (70, False, False)])
def test_real_score_has_honest_target_status(score, target, maximum):
    report = quality(lambda _: score).measure_final("Final copy.")
    assert report["ai_target_met"] is target
    assert report["ai_maximum_met"] is maximum
    assert f"{score}%" in report["user_note"]


@pytest.mark.parametrize("value", [None, True, "NaN", float("inf"), -1, 101])
def test_invalid_detector_payload_cannot_certify_human(value):
    with pytest.raises((ValueError, TypeError)):
        ai_detector._percentage(value)


@pytest.mark.parametrize("provider", ["_gptzero", "_sapling", "_originality", "_zerogpt"])
def test_missing_detector_field_is_not_zero(monkeypatch, provider):
    response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {})
    monkeypatch.setattr(ai_detector, "get_client", lambda: SimpleNamespace(post=lambda *a, **k: response))
    with pytest.raises((ValueError, RuntimeError)):
        getattr(ai_detector, provider)("Some copy.")


def test_rejected_rewrite_does_not_change_selected_score_provenance(monkeypatch):
    calls = iter([65, 40, RuntimeError("detector offline")])

    def detect(_):
        value = next(calls)
        if isinstance(value, Exception):
            raise value
        return value

    q = quality(detect)
    monkeypatch.setattr(q, "grammar_check", lambda text: {"status": "verified", "corrected": text})
    rewrites = iter(["First revised draft.", "Second revised draft."])
    monkeypatch.setattr(q, "humanize", lambda *a: Rewrite(next(rewrites), "ok"))
    monkeypatch.setattr(q, "check_meaning", lambda *a: MeaningCheck("verified", 0.95, 1))
    report = q.polish("Original draft.")
    assert report["final"] == "First revised draft."
    assert report["ai_score_after"] == 40
    assert report["ai_score_verified"] is True
    assert report["passed"] is False


def test_each_finished_post_scored_separately_and_carried_through_alex():
    seen = []
    writer = ContentWriter.__new__(ContentWriter)
    writer._quality = quality(lambda text: seen.append(text) or 28)
    result = {"posts": [{"copy": "First post.", "hashtags": "#Repair"}, {"copy": "Second post."}]}
    writer._attach_final_measurements(result)
    assert seen == ["First post.\n\n#Repair", "Second post."]
    target = {}
    _carry_content_quality({"delegations": [{"result": result}]}, target)
    assert len(target["content_quality"]) == 2
    assert "verbatim" in target["instruction"]


def test_style_edit_invalidates_earlier_passing_score(monkeypatch):
    monkeypatch.setattr(ContentWriter, "_finalize_content", lambda self, report, **kw: report)
    writer = ContentWriter.__new__(ContentWriter)
    original = "The supplied facts explain the repair process. " * 8
    final = original + "This sentence was added by the style pass."
    writer._quality = quality(lambda text: 78 if text == final else 10)
    monkeypatch.setattr(writer._quality, "polish", lambda *a: {
        "final": original, "passed": True, "humanise_rounds": 1,
        "ai_score_after": 10, "ai_score_verified": True})
    writer._last_sources = original
    monkeypatch.setattr(writer, "_strip_unsourced_claims", lambda text, sources: (text, []))
    monkeypatch.setattr(writer, "_style_pass", lambda *a: final)
    report = ContentBaseAgent._humanize_text(writer, original)
    assert report["final"] == final
    assert report["ai_score_after"] == 78
    assert report["passed"] is False


def test_short_article_revision_keeps_paragraph_editor(monkeypatch):
    writer = ContentWriter.__new__(ContentWriter)
    writer._job = SimpleNamespace(request="Shorten that introduction to one paragraph of 60 words.")
    writer._quality = quality()
    monkeypatch.setattr(writer, "_write_blog_post", lambda args: (
        {"success": True, "content": "Revised paragraph."}, {"type": "write_blog_post"}))
    result, action = writer._execute_extra("write_social_posts", {"topic": "Repair shop"})
    assert result["content"] == "Revised paragraph."
    assert result["content_quality"][0]["ai_score_after"] is None
    assert action["type"] == "write_blog_post"
