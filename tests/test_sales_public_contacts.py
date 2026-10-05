from types import SimpleNamespace

from app.services.outreach import public_contacts as contacts


def test_footer_email_is_extracted_beyond_model_text_limit(monkeypatch):
    monkeypatch.setattr("app.services.analytics.site_reader.is_public_http", lambda u: True)
    monkeypatch.setattr("app.services.analytics.site_reader.get_public", lambda *a: SimpleNamespace(
        status_code=200, headers={"content-type": "text/html"}, url="https://acme.com",
        text="<p>" + "Visible product text. "*1000 + "</p><footer>sales@acme.com</footer>"))
    page = contacts.read_page("https://acme.com")
    assert "sales@acme.com" not in page["text"]
    assert page["addresses"] == ["sales@acme.com"]


def test_footer_contact_is_read_even_after_eighty_links_and_empty_model(monkeypatch):
    seen = []
    links = [{"url": f"https://acme.com/product/{i}", "text": "Product"} for i in range(100)]
    links += [{"url": "https://acme.com/contact", "text": "Contact us"},
              {"url": "https://evil.com/contact", "text": "Contact us"}]
    def read(url):
        seen.append(url)
        return {"url": url, "text": "Contact", "links": links if len(seen) == 1 else [],
                "addresses": ["sales@acme.com"] if url.endswith("/contact") else []}
    monkeypatch.setattr(contacts, "read_page", read)
    offered = []
    pages = contacts.company_pages("acme.com", lambda links: offered.extend(links) or [])
    assert offered[0]["url"] == "https://acme.com/contact"
    assert "https://acme.com/contact" in seen and "https://evil.com/contact" not in seen
    assert pages[-1]["addresses"] == ["sales@acme.com"]
    assert len(seen) <= contacts.PAGES+1


def test_empty_model_falls_back_to_real_about_page(monkeypatch):
    seen = []
    def read(url):
        seen.append(url)
        return {"url": url, "text": "About", "addresses": [],
                "links": [{"url": "https://acme.com/about", "text": "About"}]}
    monkeypatch.setattr(contacts, "read_page", read)
    assert len(contacts.company_pages("acme.com", lambda links: [])) == 2
    assert seen[-1].endswith("/about")
