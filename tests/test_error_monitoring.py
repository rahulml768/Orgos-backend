"""Sentry is off without a DSN, and what it would send carries no message bodies or credentials."""
from app.core import error_monitoring as em


def test_without_a_dsn_nothing_starts(monkeypatch):
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert em.init() is False


def test_events_lose_request_bodies_cookies_and_credential_headers():
    event = {"request": {"data": {"message": "our pricing is 5000"}, "cookies": {"s": "1"},
                         "headers": {"Authorization": "Bearer abc", "Accept": "json"},
                         "query_string": "token=abc"}}
    out = em._scrub(event, None)["request"]
    assert "data" not in out and "cookies" not in out and "query_string" not in out
    assert out["headers"]["Authorization"] == "[removed]" and out["headers"]["Accept"] == "json"
