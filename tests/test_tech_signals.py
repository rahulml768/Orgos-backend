"""What a site's own HTML says about its build, its other subdomains, sign-in and integrations."""

from types import SimpleNamespace

import app.core.http_client as http_client
from app.services.seo.tech_signals import tech_signals

HTML = """<html><head><script src="/_next/static/chunks/main.js"></script>
<script async src="https://www.googletagmanager.com/gtag/js?id=G-1"></script></head>
<body><a href="https://app.acme.io/login">Log in</a><a href="https://api.acme.io/docs">API</a>
<a href="https://accounts.google.com/o/oauth2">Continue with Google</a>
<p>Connect Gmail, HubSpot and Slack in a click, and approve every draft before it goes out to anyone.</p>
</body></html>"""


def test_signals_are_read_from_the_page(monkeypatch):
    page = SimpleNamespace(status_code=200, url="https://acme.io/", text=HTML)
    monkeypatch.setattr(http_client, "get_client", lambda: SimpleNamespace(get=lambda *a, **k: page))
    lines = tech_signals("https://acme.io")
    assert "Built with Next.js" in lines
    assert "Web app at app.acme.io" in lines and "Separate API at api.acme.io" in lines
    assert "Google sign-in" in lines
    assert any(l.startswith("Uses Google Analytics") for l in lines)
    assert any("HubSpot" in l and "Gmail" in l for l in lines)


def test_an_unreachable_site_says_nothing(monkeypatch):
    page = SimpleNamespace(status_code=500, url="https://acme.io/", text="")
    monkeypatch.setattr(http_client, "get_client", lambda: SimpleNamespace(get=lambda *a, **k: page))
    assert tech_signals("https://acme.io") == []


def test_asset_hosts_and_campaign_microsites_are_not_listed(monkeypatch):
    html = ('<link href="https://prod-assets.stridewear.in/fonts.css"><a href="https://static.stridewear.in/x">x</a>'
            '<a href="https://citynightrun.stridewear.in/">Run</a><a href="https://help.stridewear.in/">Help</a>')
    page = SimpleNamespace(status_code=200, url="https://www.stridewear.in/", text=html)
    monkeypatch.setattr(http_client, "get_client", lambda: SimpleNamespace(get=lambda *a, **k: page))
    lines = tech_signals("https://www.stridewear.in")
    assert lines == ["Help centre at help.stridewear.in"]
