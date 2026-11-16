"""Public knowledge of a well-known company: kept only when certain, never a figure, always labelled."""

from types import SimpleNamespace

import app.core.http_client as http_client
import app.services.content.competitor_domain_resolver as resolver
import app.services.departments.marketing_setup as ms
from app.services.departments import public_knowledge as pk

FACTS = ["Sells through its own stores, its website and apps, and other retailers",
         "Runs a free membership programme with member-only products",
         "Its long-standing slogan is Move Your Way",
         "Founded in 1964 and worth $50 billion"]


def test_a_known_company_keeps_only_lasting_facts(monkeypatch):
    monkeypatch.setattr(ms, "ask_json_knowing", lambda *a, **k: {"known": True, "facts": FACTS})
    out = pk.company_profile("Stridewear", "https://www.stridewear.in", "in")
    assert out["label"] == "public knowledge"
    assert len(out["facts"]) == 3 and not any(any(c.isdigit() for c in f) for f in out["facts"])


def test_an_unsure_model_gives_nothing(monkeypatch):
    monkeypatch.setattr(ms, "ask_json_knowing", lambda *a, **k: {"known": False, "facts": FACTS})
    assert pk.company_profile("Small Studio", "https://smallstudio.example") == {}
    monkeypatch.setattr(ms, "ask_json_knowing", lambda *a, **k: {"known": True, "facts": FACTS[:2]})
    assert pk.company_profile("Stridewear", "https://www.stridewear.in") == {}


def test_rivals_are_kept_only_with_a_live_site_and_labelled(monkeypatch):
    rivals = {"rivals": [
        {"name": "Kickline", "domain": "kickline.in", "facts": ["Sells football boots and Originals lifestyle shoes",
                                                            "Known for its striped logo and foam cushioning"]},
        {"name": "Fleetfoot", "domain": "in.fleetfoot.com", "facts": ["Sells running, football and motorsport gear",
                                                            "Known for cricket and football sponsorships"]},
        {"name": "Stridewear Pro", "domain": "stridewear.in", "facts": ["The company's own line of shoes and clothing",
                                                            "Sold on the company's own website"]},
        {"name": "Ghost Co", "domain": "ghost.example", "facts": ["Sells something nobody can find online",
                                                                  "Has no site that answers"]},
    ]}
    monkeypatch.setattr(ms, "ask_json_knowing", lambda *a, **k: rivals)
    live = {"in.fleetfoot.com": "https://in.fleetfoot.com/in/en", "stridewear.in": "https://www.stridewear.in/"}

    def get(url, **k):
        host = url.split("//", 1)[1]
        if host not in live:
            raise OSError("no such host")
        return SimpleNamespace(status_code=403, url=live[host])
    monkeypatch.setattr(http_client, "get_client", lambda: SimpleNamespace(get=get))
    # kickline.in does not answer: the rival's own site is found by name instead.
    monkeypatch.setattr(resolver, "probe_own_site", lambda name, _ctx: "kickline.co.in" if name == "Kickline" else "")
    out = pk.rival_profiles({"name": "Stridewear", "website": "https://www.stridewear.in"}, set(), "in")
    assert [(r["name"], r["url"]) for r in out] == [("Kickline", "https://kickline.co.in"), ("Fleetfoot", "https://in.fleetfoot.com")]
    assert all(r["source"] == "public knowledge" and r["quote"] == "" for r in out)


def test_a_rival_already_found_on_the_web_is_not_added_twice(monkeypatch):
    monkeypatch.setattr(ms, "ask_json_knowing", lambda *a, **k: {"rivals": [
        {"name": "Fleetfoot", "domain": "in.fleetfoot.com", "facts": ["Sells running and football gear", "Known for motorsport"]}]})
    monkeypatch.setattr(http_client, "get_client",
                        lambda: SimpleNamespace(get=lambda *a, **k: SimpleNamespace(status_code=200, url="https://in.fleetfoot.com/")))
    assert pk.rival_profiles({"name": "Stridewear", "website": "https://www.stridewear.in"}, {"in.fleetfoot.com"}) == []
