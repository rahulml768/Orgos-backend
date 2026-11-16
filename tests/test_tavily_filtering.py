"""Tavily client filtering - mocks the HTTP call, so no network / no cost."""
import httpx
import pytest
import app.core.tavily_client as tav


@pytest.fixture(autouse=True)
def _keyed_and_uncached(monkeypatch):
    # CI has no key and would return [] before the mocked call; a cached result would skip it.
    monkeypatch.setattr(tav, "TAVILY_API_KEY", "test-key")
    monkeypatch.setattr(tav, "_cache", {})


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


def test_answer_is_kept_but_never_outranks_a_real_source(monkeypatch):
    """Tavily's AI summary has no URL and can be flatly wrong - asked for a company's founding
    year it gave the wrong year. It used to be inserted FIRST with score 1.0, so it
    outranked every real page and the research synthesis cited a neighbouring result's URL
    for it, manufacturing an official-looking source for a guess. Keep it, rank it last."""
    monkeypatch.setattr(tav, "_tavily_post", _fake_response())
    out = tav.web_search("q", min_score=0.4)

    answer = next(r for r in out if r.get("unsourced"))
    assert answer["content"] == "synthesised answer"
    assert answer["url"] == ""
    assert answer["score"] == 0.0
    assert out[-1] is answer, "the unsourced summary must sort below real results"
    assert out[0]["url"], "a real, citable page must come first"


def test_answer_is_formatted_as_non_citable(monkeypatch):
    """The formatted block is what an LLM reads - it must not look like a source there."""
    monkeypatch.setattr(tav, "_tavily_post", _fake_response())
    text = tav.format_results(tav.web_search("q", min_score=0.4))

    line = next(ln for ln in text.splitlines() if "synthesised answer" in ln.lower()
                or "NOT EVIDENCE" in ln)
    assert "NOT EVIDENCE" in text
    assert "never be cited" in text
    # Every "Source:" line in the block belongs to a result that really has a URL.
    assert text.count("Source:") == len([r for r in tav.web_search("q", min_score=0.4) if r.get("url")])
    assert line


def test_max_results_cap(monkeypatch):
    monkeypatch.setattr(tav, "_tavily_post", _fake_response())
    out = tav.web_search("q", max_results=1, min_score=0.0)
    # answer + at most max_results content rows
    content_rows = [r for r in out if r.get("url")]
    assert len(content_rows) <= 1


def test_include_and_exclude_domains_in_payload(monkeypatch):
    captured = {}
    monkeypatch.setattr(tav, "_tavily_post", _fake_response(captured))
    tav.web_search("q", include_domains=["blog.example.com"], exclude_domains=["spam.com"])
    assert captured["include_domains"] == ["blog.example.com"]
    assert "spam.com" in captured["exclude_domains"]
    assert "pinterest.com" in captured["exclude_domains"]  # default junk excluded


def test_empty_api_key(monkeypatch):
    monkeypatch.setattr(tav, "TAVILY_API_KEY", "")
    assert tav.web_search("q") == []
