"""Website crawler crawl() flow - mocks HTTP and text extraction, so the
multi-page discovery + assembly + thin-detection logic is tested without network."""
import httpx
import app.services.seo.website_crawler as wcm
from app.services.seo.website_crawler import WebsiteCrawler

HOME = """<html><body>
  <a href="/about">About</a>
  <a href="/pricing">Pricing</a>
  <a href="https://twitter.com/acme">ext</a>
  <p>Acme builds analytics.</p>
</body></html>"""

SUBPAGE = "<html><body><article><p>" + ("Lots of real content. " * 30) + "</p></article></body></html>"


def _wire(monkeypatch, pages_text="Real extracted page content. " * 12):  # >200 chars
    def fake_get(url):
        body = HOME if url.rstrip("/").endswith("acme.com") else SUBPAGE
        return httpx.Response(200, text=body)
    monkeypatch.setattr(wcm, "_get", fake_get)
    monkeypatch.setattr(WebsiteCrawler, "_extract", staticmethod(lambda html: pages_text))


def test_crawl_collects_homepage_and_key_pages(monkeypatch):
    _wire(monkeypatch)
    out = WebsiteCrawler().crawl("acme.com")
    assert out["url"] == "https://acme.com"
    # homepage + about + pricing discovered (external twitter excluded)
    assert any(p.endswith("/about") for p in out["pages"])
    assert any(p.endswith("/pricing") for p in out["pages"])
    assert all("twitter.com" not in p for p in out["pages"])
    assert out["thin"] is False


def test_crawl_thin_when_no_content(monkeypatch):
    _wire(monkeypatch, pages_text="")  # extraction returns nothing → thin
    out = WebsiteCrawler().crawl("acme.com")
    assert out["thin"] is True
    assert out["combined_text"] == ""


def test_crawl_handles_fetch_failure(monkeypatch):
    def boom(url):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(wcm, "_get", boom)
    out = WebsiteCrawler().crawl("acme.com")
    assert out["pages"] == [] and out["thin"] is True
