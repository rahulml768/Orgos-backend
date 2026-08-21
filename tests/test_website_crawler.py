"""Pure-logic tests for the website crawler (no network)."""
from app.services.seo.website_crawler import WebsiteCrawler

wc = WebsiteCrawler()


# ── url normalization ──

def test_normalize_adds_scheme():
    assert WebsiteCrawler._normalize("acme.com") == "https://acme.com"


def test_normalize_keeps_scheme():
    assert WebsiteCrawler._normalize("http://acme.com") == "http://acme.com"


def test_normalize_empty():
    assert WebsiteCrawler._normalize("   ") == ""


# ── link discovery + prioritization ──

def test_links_same_domain_only(sample_html):
    links = wc._prioritized_links(sample_html, "https://acme.com")
    # external (twitter) must be excluded
    assert all("twitter.com" not in l for l in links)
    assert all(l.startswith("https://acme.com") for l in links)


def test_links_prioritizes_key_pages(sample_html):
    links = wc._prioritized_links(sample_html, "https://acme.com")
    # about/pricing/features should rank above the blog post
    top = " ".join(links[:3])
    assert "about" in top and "pricing" in top


def test_links_dedupes_anchors(sample_html):
    links = wc._prioritized_links(sample_html, "https://acme.com")
    # /about and /about#team collapse to one
    abouts = [l for l in links if l.rstrip("/").endswith("/about")]
    assert len(abouts) == 1


def test_extract_returns_text(sample_html):
    text = WebsiteCrawler._extract(sample_html)
    assert "Acme builds analytics" in text
