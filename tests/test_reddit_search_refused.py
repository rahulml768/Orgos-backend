"""A Reddit search the provider refused says so, instead of reporting that no threads exist."""
from app.services.content import social_research_service as svc


def test_refused_search_is_an_error_not_an_empty_result(monkeypatch):
    monkeypatch.setattr("app.core.tavily_client.web_search", lambda *a, **k: [])
    monkeypatch.setattr("app.core.tavily_client.unavailable_reason",
                        lambda *a, **k: "Web search is unavailable right now (HTTP 432).")
    out = svc._reddit_search_via_web("ai receptionist")
    assert out["success"] is False and "432" in out["error"]


def test_a_working_search_with_no_threads_is_still_an_empty_result(monkeypatch):
    monkeypatch.setattr("app.core.tavily_client.web_search", lambda *a, **k: [])
    monkeypatch.setattr("app.core.tavily_client.unavailable_reason", lambda *a, **k: "")
    out = svc._reddit_search_via_web("ai receptionist")
    assert out["success"] is True and out["posts"] == []
