"""Sample prospects in the homepage preview: only real buyers, on their own sites, or none."""

from app.services.company import site_preview_service as sp
from app.services.company import site_prospects as pr


def _with_preview(monkeypatch):
    plan = {"name": "Acme", "sells": "Invoicing software for plumbing businesses", "audience": "plumbers",
            "goal": "Grow sales", "plan": [{"slug": "sales-casey", "task": "Reach plumbing firms"}],
            "also": [{"slug": "sales-dana", "task": "Target small plumbing firms"}]}
    monkeypatch.setattr(pr, "cached", lambda host, focus="": plan if host == "acme.com" else None)
    pr._cache.clear()


def _results(*pairs):
    return [{"title": t, "url": u, "content": "family run plumbers serving homes across the county"} for t, u in pairs]


EV = "family run plumbers serving homes across the county"
FIT = {"fit": "high", "evidence": "plumbers serving homes across the county"}


def test_a_prospects_website_must_be_its_own():
    assert pr.own_site("EmberTribe", "embertribe.com")
    assert pr.own_site("Scopic Studios", "scopicstudios.com")
    assert not pr.own_site("Anthropic", "builtinsf.com")
    assert not pr.own_site("Zoom", "careers.zoom.us")


def test_two_searches_merge_and_only_buyers_that_are_not_rivals_on_their_own_sites_stay(monkeypatch):
    _with_preview(monkeypatch)
    searched = []

    def search(q, **kw):
        searched.append((q, kw["exclude_domains"]))
        if "plumbing" in q:
            return _results(("Ace", "https://aceplumbing.com/"), ("Best", "https://bestpipes.co.uk/"),
                            ("Jobs", "https://builtinsf.com/company/x"))
        return _results(("Ace again", "https://aceplumbing.com/about"), ("City", "https://cityplumbers.com/"),
                        ("Rival", "https://rivalinvoice.com/"), ("Delta", "https://deltaheating.com/"))

    replies = iter([
        {"queries": ["site:linkedin.com plumbing companies OR firms", "heating engineers \"family run\""]},
        {"prospects": [
            {"name": "Ace Plumbing", "url": "https://aceplumbing.com/", "relation": "buyer", "sells": "plumbing", "why": "Busy firm", **FIT},
            {"name": "Best Pipes", "url": "https://bestpipes.co.uk/", "relation": "buyer", "sells": "plumbing", "why": "Growing", "fit": "medium", "evidence": "family run plumbers serving"},
            {"name": "City Plumbers", "url": "https://cityplumbers.com/", "relation": "buyer", "sells": "plumbing", "why": "Many jobs", **FIT},
            {"name": "Rival Invoice", "url": "https://rivalinvoice.com/", "relation": "buyer", "sells": "invoicing app", "why": "x", **FIT},
            {"name": "Delta Heating", "url": "https://deltaheating.com/", "relation": "competitor", "sells": "heating", "why": "x"},
            {"name": "Anthropic", "url": "https://builtinsf.com/company/x", "relation": "buyer", "sells": "AI", "why": "x", **FIT},
            {"name": "Made Up", "url": "https://madeup.com/", "relation": "buyer", "sells": "x", "why": "not a result", **FIT}]},
        {"alternatives": ["rivalinvoice.com"]},
    ])
    monkeypatch.setattr("app.services.departments.marketing_setup.ask_json", lambda prompt, tokens=0: next(replies))
    monkeypatch.setattr("app.core.tavily_client.web_search", search)

    got = pr.prospects("acme.com")
    # High fit first; each listed with the words from its own result that show it.
    assert [p["website"] for p in got["prospects"]] == ["aceplumbing.com", "cityplumbers.com", "bestpipes.co.uk"]
    assert got["prospects"][0]["evidence"] == "plumbers serving homes across the county"
    assert got["queries"] == ["plumbing companies firms", "heating engineers family run"]
    assert all("acme.com" in ex and "linkedin.com" in ex for _, ex in searched)
    assert pr.cached_prospects("acme.com") is got


def test_fewer_than_three_clear_buyers_shows_none(monkeypatch):
    _with_preview(monkeypatch)
    replies = iter([{"queries": ["plumbing firms"]},
                    {"prospects": [{"name": "Ace Plumbing", "url": "https://aceplumbing.com/", "relation": "buyer",
                                    "sells": "plumbing", "why": "Busy", **FIT}]},
                    {"alternatives": []}])
    monkeypatch.setattr("app.services.departments.marketing_setup.ask_json", lambda prompt, tokens=0: next(replies))
    monkeypatch.setattr("app.core.tavily_client.web_search", lambda q, **kw: _results(("Ace", "https://aceplumbing.com/")))
    assert pr.prospects("acme.com")["prospects"] == []


def test_prospects_need_the_preview_first():
    sp._cache.clear()
    assert "error" in pr.prospects("never-previewed.com")


def test_country_domains_count_as_the_companys_own():
    assert pr.own_site("Best Pipes", "bestpipes.co.uk")
    assert not pr.own_site("Best Pipes", "plumbingdirectory.co.uk")


def test_queries_describe_the_buyer_not_the_product(monkeypatch):
    monkeypatch.setattr("app.services.departments.marketing_setup.ask_json", lambda prompt, tokens=0: {
        "queries": ["independent creative agency project management platform",
                    "full service marketing firm looking for workflow automation tools", "software"]})
    assert pr._queries("brief") == ["independent creative agency", "full service marketing firm"]



def test_a_company_is_not_listed_on_evidence_its_own_result_does_not_contain(monkeypatch):
    assert pr._in_result("plumbers serving homes across", EV) == "plumbers serving homes across"
    assert pr._in_result("award winning plumbing team", EV) == ""          # not in the result
    assert pr._in_result("plumbers", EV) == ""                              # too short to show anything
