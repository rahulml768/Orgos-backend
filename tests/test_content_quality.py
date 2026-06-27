"""Content quality gate — AI-likeness heuristic, meaning guard, and the polish
loop. Pure/mocked: no network, no LLM, no cost."""

import app.services.content_quality as cq
from app.services.content_quality import ContentQuality, ai_likeness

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


def test_meaning_guard_blocks_drift(monkeypatch):
    # Orthogonal embeddings -> cosine ~0 -> meaning NOT preserved.
    import app.core.embedding_client as ec
    calls = iter([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    monkeypatch.setattr(ec, "embed_text", lambda *a, **k: next(calls))
    assert ContentQuality.meaning_preserved("original meaning", "totally different") is False


def test_meaning_guard_allows_similar(monkeypatch):
    import app.core.embedding_client as ec
    same = [0.6, 0.5, 0.4]
    monkeypatch.setattr(ec, "embed_text", lambda *a, **k: same)
    assert ContentQuality.meaning_preserved("x", "y") is True


def test_meaning_guard_fails_open(monkeypatch):
    # If embeddings blow up, don't block the rewrite (return True).
    import app.core.embedding_client as ec
    def boom(*a, **k):
        raise RuntimeError("no embeddings")
    monkeypatch.setattr(ec, "embed_text", boom)
    assert ContentQuality.meaning_preserved("x", "y") is True


def test_polish_humanises_and_preserves_meaning(monkeypatch):
    q = ContentQuality()
    # No grammar issues; humanize returns the human-style text; meaning preserved.
    monkeypatch.setattr(q, "grammar_check", lambda t: {"issues": 2, "corrected": t, "samples": []})
    monkeypatch.setattr(q, "humanize", lambda t, ct="blog": HUMAN_TEXT)
    monkeypatch.setattr(ContentQuality, "meaning_preserved", staticmethod(lambda a, b: True))

    report = q.polish(AI_TEXT, "blog")
    assert report["ai_score_before"] > report["ai_score_after"], "humanise should lower AI-likeness"
    assert report["humanise_rounds"] >= 1
    assert report["grammar_issues_fixed"] == 2
    assert report["passed"] is True
    assert report["final"] == HUMAN_TEXT


def test_polish_rejects_meaning_drift(monkeypatch):
    q = ContentQuality()
    monkeypatch.setattr(q, "grammar_check", lambda t: {"issues": 0, "corrected": t, "samples": []})
    monkeypatch.setattr(q, "humanize", lambda t, ct="blog": "completely unrelated rewrite text")
    # Drift detected -> keep original, don't adopt the rewrite.
    monkeypatch.setattr(ContentQuality, "meaning_preserved", staticmethod(lambda a, b: False))

    report = q.polish(AI_TEXT, "blog")
    assert report["final"] == AI_TEXT, "drifting rewrite must be rejected"
    assert report["humanise_rounds"] == 0
