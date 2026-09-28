"""Content quality gate - AI-likeness heuristic, meaning guard, and the polish
loop. Pure/mocked: no network, no LLM, no cost."""

import app.services.content.content_quality as cq
from app.services.content.content_quality import (ContentQuality, MeaningCheck, Rewrite,
                                                  ai_likeness)

CLEAN_GRAMMAR = lambda t: {"status": "verified", "issues": 0, "corrected": t, "samples": []}
SAME_MEANING = staticmethod(lambda a, b: MeaningCheck("verified", 0.95, 1))

AI_TEXT = (
    "In today's fast-paced world, it is important to note that businesses must leverage robust "
    "solutions. Furthermore, organizations should delve into seamless strategies. Moreover, companies "
    "need to navigate the ever-evolving landscape. It is important to note that success requires "
    "cutting-edge approaches. Furthermore, leaders must leverage data to drive growth in a seamless "
    "manner across all the departments and teams in the organization today and tomorrow."
)
HUMAN_TEXT = (
    "Most teams overthink this. They really do. I watched a startup burn six months building a feature "
    "nobody asked for, because the founder was sure he knew best. Here's what works: ship small, listen "
    "hard, fix fast. Talk to ten customers this week. Not a survey. Real calls. You'll learn more in an "
    "hour than in a whole quarter of guessing. That's the trick."
)


def test_ai_likeness_discriminates():
    ai = ai_likeness(AI_TEXT)
    human = ai_likeness(HUMAN_TEXT)
    assert ai > human, f"AI text ({ai}) should score higher than human ({human})"
    assert ai >= 45, f"clearly-AI text should score high, got {ai}"
    assert human <= 35, f"human-like text should score low, got {human}"


def test_ai_likeness_ignores_tiny_text():
    assert ai_likeness("Too short.") == 0


def test_meaning_check_fails_on_drift(monkeypatch):
    import app.core.embedding_client as ec
    monkeypatch.setattr(ec, "embed_texts", lambda texts: [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    assert ContentQuality.check_meaning("original meaning", "totally different").status == "failed"


def test_meaning_check_verifies_similar(monkeypatch):
    import app.core.embedding_client as ec
    monkeypatch.setattr(ec, "embed_texts", lambda texts: [[0.6, 0.5, 0.4]] * len(texts))
    assert ContentQuality.check_meaning("x", "y").status == "verified"


def test_meaning_check_without_embeddings_is_unavailable_not_verified(monkeypatch):
    import app.core.embedding_client as ec
    def boom(*a, **k):
        raise RuntimeError("no embeddings")
    monkeypatch.setattr(ec, "embed_texts", boom)
    assert ContentQuality.check_meaning("x", "y").status == "unavailable"
    monkeypatch.setattr(ec, "embed_texts", lambda texts: [None] * len(texts))
    assert ContentQuality.check_meaning("x", "y").status == "unavailable"


def test_polish_humanises_and_preserves_meaning(monkeypatch):
    # A pass now requires a REAL detector's verdict, so inject one. (Using the heuristic
    # as the "detector" keeps the scores identical to the original test.)
    q = ContentQuality(ai_detector=ai_likeness)
    # No grammar issues; humanize returns the human-style text; meaning preserved.
    monkeypatch.setattr(q, "grammar_check", lambda t: {**CLEAN_GRAMMAR(t), "issues": 2})
    monkeypatch.setattr(q, "humanize", lambda t, ct="blog": Rewrite(HUMAN_TEXT, "ok"))
    monkeypatch.setattr(ContentQuality, "check_meaning", SAME_MEANING)

    report = q.polish(AI_TEXT, "blog")
    assert report["ai_score_before"] > report["ai_score_after"], "humanise should lower AI-likeness"
    assert report["humanise_rounds"] >= 1
    assert report["grammar_issues_fixed"] == 2
    assert report["ai_score_verified"] is True
    assert report["passed"] is True
    assert report["final"] == HUMAN_TEXT


def test_heuristic_alone_can_never_report_a_pass(monkeypatch):
    """Regression, measured in production: this heuristic scored a draft 8/100 while
    ZeroGPT scored the same text 70.5% AI. It grades exactly the three things `humanize`
    is prompted to optimise (burstiness, a fixed cliché list, contraction rate), so the
    humaniser games the scoreboard. An unverified proxy must report "unverified", never
    "passed" - otherwise AI copy ships with a clean bill of health."""
    q = ContentQuality(ai_detector=None)  # no real detector configured
    monkeypatch.setattr(q, "grammar_check", CLEAN_GRAMMAR)
    monkeypatch.setattr(q, "humanize", lambda t, ct="blog": Rewrite(HUMAN_TEXT, "ok"))
    monkeypatch.setattr(ContentQuality, "check_meaning", SAME_MEANING)

    report = q.polish(AI_TEXT, "blog")
    assert report["humanise_rounds"] >= 1, "it still humanises"
    assert report["ai_score_after"] <= 25, "and the proxy score even looks clean"
    assert report["ai_score_verified"] is False
    assert report["ai_score_source"] == "heuristic"
    assert report["passed"] is False, "but a proxy cannot certify a pass"


def test_real_detector_verdict_is_reported_as_verified(monkeypatch):
    q = ContentQuality(ai_detector=lambda t: 70)   # e.g. what ZeroGPT actually said
    monkeypatch.setattr(q, "grammar_check", CLEAN_GRAMMAR)
    monkeypatch.setattr(q, "humanize", lambda t, ct="blog": Rewrite(None, "unavailable"))
    report = q.polish(AI_TEXT, "blog")
    assert report["ai_score_verified"] is True
    assert report["passed"] is False, "70 is way over the target - must not pass"


def test_polish_rejects_meaning_drift(monkeypatch):
    q = ContentQuality()
    monkeypatch.setattr(q, "grammar_check", CLEAN_GRAMMAR)
    monkeypatch.setattr(q, "humanize", lambda t, ct="blog": Rewrite("completely unrelated rewrite text.", "ok"))
    # Drift detected -> keep original, don't adopt the rewrite.
    monkeypatch.setattr(ContentQuality, "check_meaning", staticmethod(lambda a, b: MeaningCheck("failed", 0.2, 1)))

    report = q.polish(AI_TEXT, "blog")
    assert report["final"] == AI_TEXT, "drifting rewrite must be rejected"
    assert report["humanise_rounds"] == 0


def test_polish_reports_when_humaniser_cannot_run(monkeypatch):
    """Regression: humanize() hardcoded Groq, so on LLM_PROVIDER=grok with no
    GROQ_API_KEY every call raised, the except swallowed it, the text came back
    unchanged and polish still reported a score. Un-humanised text must never be
    reported as passed - the gate did not run."""
    q = ContentQuality()
    monkeypatch.setattr(q, "grammar_check", CLEAN_GRAMMAR)
    monkeypatch.setattr(q, "humanize", lambda t, ct="blog": Rewrite(None, "unavailable"))  # humaniser down

    report = q.polish(AI_TEXT, "blog")
    assert report["error"] == "humaniser_unavailable"
    assert report["passed"] is False, "raw AI text must never report a pass"
    assert report["humanise_rounds"] == 0
    assert report["final"] == AI_TEXT


def test_passing_requires_the_gate_to_actually_run(monkeypatch):
    """Even already-clean text has to go through one real humanise round to pass."""
    q = ContentQuality()
    monkeypatch.setattr(q, "grammar_check", CLEAN_GRAMMAR)
    monkeypatch.setattr(q, "humanize", lambda t, ct="blog": Rewrite(None, "unavailable"))
    report = q.polish(HUMAN_TEXT, "blog")
    assert report["ai_score_after"] <= 25, "fixture should score clean"
    assert report["passed"] is False, "a clean score is not a pass if nothing was humanised"


def test_headings_do_not_fake_burstiness():
    """Regression: `_SENT_SPLIT` only breaks on .!? and headings carry no terminal
    punctuation, so a heading merged into the next paragraph and manufactured fake
    sentence-length variance - a uniform corporate page scored as 'bursty' (human).
    Headings must be excluded from the prose measured."""
    prose = cq._prose_sentences(
        "Our Core Services\n\n"
        "We run programs that increase organic traffic and improve visibility. "
        "Our work covers audits, on-page optimization, and ongoing tracking.\n\n"
        "Website Development\n\n"
        "We create custom websites built for performance, security and conversion."
    )
    joined = " ".join(prose)
    assert "Our Core Services" not in joined
    assert "Website Development" not in joined
    assert len(prose) == 3, f"expected only the 3 real sentences, got {prose}"


def test_prose_sentences_keeps_short_real_sentences():
    """Short sentences WITH terminal punctuation are prose (high burstiness is the
    human signal we're measuring) - only unpunctuated labels get dropped."""
    prose = cq._prose_sentences("They really do. Not a survey. Real calls.")
    assert len(prose) == 3
