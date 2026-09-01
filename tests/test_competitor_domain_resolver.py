from app.services.content.competitor_domain_resolver import (
    _match_profile_domains,
    _normalize_host,
    _root_domain,
    _tokens,
)


def test_tokens():
    assert "hubspot" in _tokens("HubSpot CRM")
    assert "zoho" in _tokens("Zoho")


def test_normalize_host():
    assert _normalize_host("https://www.hubspot.com/pricing") == "hubspot.com"
    assert _normalize_host("https://blog.hubspot.com/marketing") == "blog.hubspot.com"


def test_root_domain():
    assert _root_domain("blog.hubspot.com") == "hubspot.com"
    assert _root_domain("hubspot.com") == "hubspot.com"


def test_match_profile_domains():
    trusted = ["hubspot.com", "blog.hubspot.com", "searchenginejournal.com"]
    matched = _match_profile_domains("HubSpot", trusted)
    assert "hubspot.com" in matched
    assert "searchenginejournal.com" not in matched


def test_discovery_only_keeps_the_competitors_own_domains(monkeypatch):
    """A domain is the competitor's OWN only if their name is in it.

    _domain_scores gives that a bonus but never required it, so the winners were whichever
    hosts the search happened to return most of. A live run for Ahrefs resolved to
    ['saleshive.com', 'capterra.com'] with ahrefs.com absent entirely - every query was then
    scoped site:saleshive.com and a B2B sales blog was reported as an OFFICIAL Ahrefs source.
    """
    import app.services.content.competitor_domain_resolver as mod

    raw = [
        {"url": "https://saleshive.com/blog/ahrefs-guide", "score": 0.8},
        {"url": "https://saleshive.com/vendors/ahrefs", "score": 0.8},
        {"url": "https://www.capterra.com/p/176340/Ahrefs", "score": 0.7},
        {"url": "https://ahrefs.com/pricing", "score": 0.6},
    ]
    monkeypatch.setattr(mod, "tavily_search", lambda *a, **k: raw)

    resolver = mod.CompetitorDomainResolver("c1")
    monkeypatch.setattr(resolver._search, "profile", lambda cid: {"trusted_sources": []})
    resolved = resolver.resolve("Ahrefs")

    assert "ahrefs.com" in resolved.domains
    assert "saleshive.com" not in resolved.domains
    assert "capterra.com" not in resolved.domains


def test_no_own_domain_found_means_no_whitelist(monkeypatch):
    """Empty is the honest answer - the dossier then runs an unwhitelisted factual search
    instead of trusting whatever third-party pages ranked."""
    import app.services.content.competitor_domain_resolver as mod

    monkeypatch.setattr(mod, "tavily_search", lambda *a, **k: [
        {"url": "https://saleshive.com/blog/ahrefs-guide", "score": 0.9},
        {"url": "https://www.capterra.com/p/176340/Ahrefs", "score": 0.9},
    ])
    resolver = mod.CompetitorDomainResolver("c1")
    monkeypatch.setattr(resolver._search, "profile", lambda cid: {"trusted_sources": []})
    resolved = resolver.resolve("Ahrefs")

    assert resolved.domains == []
    assert resolved.primary is None
