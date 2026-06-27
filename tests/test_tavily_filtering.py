"""Tavily client filtering — mocks the HTTP call, so no network / no cost."""
import httpx
import app.core.tavily_client as tav


def _fake_response(payload_capture=None):
    def fake_post(payload):
        if payload_capture is not None:
            payload_capture.update(payload)
        return httpx.Response(200, json={
            "answer": "synthesised answer",
            "results": [
                {"title": "High", "url": "http://a", "content": "x", "score": 0.91},
                {"title": "Mid", "url": "http://b", "content": "y", "score": 0.55},
                {"title": "Low junk", "url": "http://c", "content": "z", "score": 0.21},
            ],
        })
    return fake_post


def test_score_filtering_drops_low(monkeypatch):
    monkeypatch.setattr(tav, "_tavily_post", _fake_response())
    out = tav.web_search("q", max_results=5, min_score=0.4)
    titles = [r["title"] for r in out]
    assert "Low junk" not in titles      # 0.21 < 0.4 dropped
    assert "High" in titles and "Mid" in titles


def test_answer_included(monkeypatch):
    monkeypatch.setattr(tav, "_tavily_post", _fake_response())
    out = tav.web_search("q", min_score=0.4)
    assert out[0]["title"] == "Synthesised answer" or out[0]["content"] == "synthesised answer"


def test_max_results_cap(monkeypatch):
    monkeypatch.setattr(tav, "_tavily_post", _fake_response())
    out = tav.web_search("q", max_results=1, min_score=0.0)
    # answer + at most max_results content rows
    content_rows = [r for r in out if r.get("url")]
    assert len(content_rows) <= 1


def test_include_and_exclude_domains_in_payload(monkeypatch):
    captured = {}
    monkeypatch.setattr(tav, "_tavily_post", _fake_response(captured))
    tav.web_search("q", include_domains=["blog.hubspot.com"], exclude_domains=["spam.com"])
    assert captured["include_domains"] == ["blog.hubspot.com"]
    assert "spam.com" in captured["exclude_domains"]
    assert "pinterest.com" in captured["exclude_domains"]  # default junk excluded


def test_empty_api_key(monkeypatch):
    monkeypatch.setattr(tav, "TAVILY_API_KEY", "")
    assert tav.web_search("q") == []
