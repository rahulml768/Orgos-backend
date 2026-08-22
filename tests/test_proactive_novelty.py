"""Novelty gates for daily briefing / proactive — stop identical mornings."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.repositories.suggestion_repository import SuggestionRepository
from app.services.company.proactive_service import ProactiveService


def test_site_health_cooldown_blocks_unchanged_score():
    svc = ProactiveService.__new__(ProactiveService)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    svc._memory = type("M", (), {
        "get_by_type": staticmethod(
            lambda *_a, **_k: [{"content": f"{today}|72"}]),
    })()
    assert svc._site_health_is_news("cid", {"performance_score": 72}) is False
    assert svc._site_health_is_news("cid", {"performance_score": 80}) is True


def test_site_health_cooldown_expires():
    svc = ProactiveService.__new__(ProactiveService)
    old = (datetime.now(timezone.utc) - timedelta(days=6)).strftime("%Y-%m-%d")
    svc._memory = type("M", (), {
        "get_by_type": staticmethod(
            lambda *_a, **_k: [{"content": f"{old}|72"}]),
    })()
    assert svc._site_health_is_news("cid", {"performance_score": 72}) is True


def test_do_not_repeat_merges_outcomes():
    repo = SuggestionRepository.__new__(SuggestionRepository)
    repo.rejected = lambda *_a, **_k: [  # type: ignore
        {"suggestion": "Run SEO audit", "skeleton": "run seo audit", "outcome": "rejected"},
    ]
    repo.ignored = lambda *_a, **_k: [  # type: ignore
        {"suggestion": "Run an SEO audit again", "skeleton": "run seo audit",
         "outcome": "ignored"},
        {"suggestion": "Raise ad budget", "skeleton": "raise ad budget", "outcome": "ignored"},
    ]
    repo.pending = lambda *_a, **_k: [  # type: ignore
        {"suggestion": "Draft Q3 plan", "skeleton": "draft q3 plan", "outcome": "pending"},
    ]
    rows = SuggestionRepository.do_not_repeat(repo, "cid", limit=10)
    skeletons = {r["skeleton"] for r in rows}
    assert "run seo audit" in skeletons
    assert "raise ad budget" in skeletons
    assert "draft q3 plan" in skeletons
    assert len([r for r in rows if r["skeleton"] == "run seo audit"]) == 1


def test_recent_work_days_cap_is_set():
    assert ProactiveService.RECENT_WORK_DAYS <= 21
    assert ProactiveService.SITE_HEALTH_COOLDOWN_DAYS >= 3
    assert ProactiveService.SITE_HEALTH_SCORE_DELTA >= 3


def test_signals_include_novelty_rule():
    svc = ProactiveService.__new__(ProactiveService)
    svc._waiting = lambda *_a, **_k: ""  # type: ignore
    svc._owed = lambda *_a, **_k: ""  # type: ignore
    svc._inbox = lambda *_a, **_k: ""  # type: ignore
    svc._initiatives = lambda *_a, **_k: ""  # type: ignore
    svc._at_risk = lambda *_a, **_k: ""  # type: ignore
    svc._plan_ladder = lambda *_a, **_k: ""  # type: ignore
    svc._horizon = lambda *_a, **_k: "- tomorrow: demo"  # type: ignore
    svc._measured_goals = lambda *_a, **_k: ""  # type: ignore
    svc._outside = lambda *_a, **_k: ""  # type: ignore
    svc._recent_work = lambda *_a, **_k: ""  # type: ignore
    svc._already_refused = lambda *_a, **_k: ""  # type: ignore
    svc._yesterday_digest = lambda *_a, **_k: ""  # type: ignore
    text = svc._signals("cid")
    assert "NOVELTY RULE" in text
    assert "NOTHING_TO_REPORT" in text
