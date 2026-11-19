"""A competitor analysis covers the rivals the founder named, read on their own sites, before the ones
research found; a rival's price comes from its own page about its own plans, read whole, never from a page
comparing several products; and one rival is one entry. Pure and mocked: no database, no search, no model."""

from types import SimpleNamespace

from app.services.departments import marketing_setup as ms


class Response(SimpleNamespace):
    pass


def http(pages: dict):
    """A stand-in for the shared HTTP client: URL -> (final URL, HTML)."""
    def get(url, **_k):
        landed, html = pages.get(url, (url, None))
        return Response(status_code=200 if html is not None else 404, text=html or "", url=landed)
    return SimpleNamespace(get=get)


HOME = ("<html><head><title>Work Desk | Agency work management</title></head><body>"
        "<h1>Run every client project in one place</h1><p>Tasks, chat and client portals for agencies.</p>"
        "<a href='/features'>Features</a><a href='/pricing'>Pricing</a></body></html>")
PRICING = ("<html><body><h1>Plans</h1><p>Starter: $12 per user per month, billed yearly.</p>"
           "<p>Pro: $20 per user per month.</p></body></html>")


def test_a_named_rival_is_read_on_its_own_site_with_its_pricing_page(monkeypatch):
    monkeypatch.setattr("app.core.http_client.get_client", lambda: http({
        "https://workdesk.example": ("https://workdesk.example/", HOME),
        "https://workdesk.example/pricing": ("https://workdesk.example/pricing", PRICING)}))
    name, pages = ms._own_pages("workdesk.example")
    assert name == "Work Desk"
    assert [p["url"] for p in pages] == ["https://workdesk.example/", "https://workdesk.example/pricing"]
    assert "client portals for agencies" in pages[0]["content"]
    assert "$12 per user per month, billed yearly" in pages[1]["content"]


def test_the_name_is_the_part_of_the_title_that_carries_the_domain(monkeypatch):
    html = HOME.replace("Work Desk | Agency work management", "All-in-One Agency Software | Workdesk")
    monkeypatch.setattr("app.core.http_client.get_client", lambda: http({
        "https://workdesk.example": ("https://workdesk.example/?", html)}))
    name, pages = ms._own_pages("workdesk.example")
    assert name == "Workdesk" and pages[0]["url"] == "https://workdesk.example/"
    monkeypatch.setattr("app.core.http_client.get_client", lambda: http({
        "https://workdesk.example": ("https://workdesk.example/", HOME.replace("Work Desk | ", ""))}))
    assert ms._own_pages("workdesk.example")[0] == ""        # no part names it; the caller uses the domain


def test_a_named_rival_whose_site_refuses_us_is_found_in_the_search_index(monkeypatch):
    monkeypatch.setattr("app.repositories.search_config_repository.SearchConfigRepository",
                        lambda: SimpleNamespace(get=lambda cid: {"competitors": ["bigbrand.example"]}))
    monkeypatch.setattr(ms, "_own_pages", lambda host: ("", []))
    monkeypatch.setattr(ms, "_search", lambda query, **k: [
        {"url": "https://evilbigbrand.example/x", "content": "Not them"},
        {"url": "https://shop.bigbrand.example/running", "content": "Running shoes for every runner."}])
    named = ms.founder_named({"id": "co", "website": "https://ourco.example"})
    assert named[0]["url"] == "https://shop.bigbrand.example/running" and "read" not in named[0]


def test_a_site_that_lands_on_another_domain_is_not_read_as_the_rival(monkeypatch):
    monkeypatch.setattr("app.core.http_client.get_client", lambda: http({
        "https://workdesk.example": ("https://parked-domains.example/", HOME)}))
    assert ms._own_pages("workdesk.example") == ("", [])


def test_the_founders_competitors_are_all_read_first_and_none_is_dropped(monkeypatch):
    monkeypatch.setattr("app.repositories.search_config_repository.SearchConfigRepository",
                        lambda: SimpleNamespace(get=lambda cid: {"competitors": [
                            "workdesk.example", "Plan Hub", "ourco.example", "silent.example", "workdesk.example"]}))
    monkeypatch.setattr("app.services.content.competitor_domain_resolver.probe_own_site",
                        lambda name, about="": "planhub.example" if name == "Plan Hub" else None)
    read = {"workdesk.example": ("Work Desk", [{"url": "https://workdesk.example/", "content": "Home"},
                                               {"url": "https://workdesk.example/pricing", "content": "Plans"}]),
            "planhub.example": ("", [{"url": "https://planhub.example/", "content": "Plan Hub home"}])}
    monkeypatch.setattr(ms, "_own_pages", lambda host: read.get(host, ("", [])))
    named = ms.founder_named({"id": "co", "website": "https://ourco.example", "description": "Agency software."})
    assert [(c["name"], c["url"], c["status"]) for c in named] == [
        ("Work Desk", "https://workdesk.example/", "named by the founder"),
        ("Plan Hub", "https://planhub.example/", "named by the founder"),
        ("Silent", "https://silent.example", "named by the founder")]
    assert named[0]["more_pages"] == [{"url": "https://workdesk.example/pricing", "content": "Plans"}]
    assert named[2]["read"].startswith("not read") and "more_pages" not in named[2]
    assert ms.founder_named({"website": "https://ourco.example"}) == []   # no company, no lookup


def test_research_fills_the_room_left_and_lends_its_pages_to_a_named_rival_it_could_read():
    named = [{"name": "Work Desk", "url": "https://workdesk.example/", "status": "named by the founder"},
             {"name": "Silent", "url": "https://silent.example", "status": "named by the founder",
              "read": "not read - its site did not answer", "quote": "", "page_excerpt": ""}]
    found = [{"name": "Work Desk", "url": "https://www.workdesk.example/tour", "quote": "q"},
             {"name": "Silent", "url": "https://silent.example/product", "quote": "Silent ships boards.",
              "page_excerpt": "Silent ships boards for teams."},
             *({"name": f"Rival {i}", "url": f"https://rival{i}.example"} for i in range(9))]
    out = ms.named_first(named, found)
    assert [c["name"] for c in out][:3] == ["Work Desk", "Silent", "Rival 0"] and len(out) == ms.MAX_RIVALS
    assert out[1]["page_excerpt"] == "Silent ships boards for teams." and "read" not in out[1]
    assert out[0]["url"] == "https://workdesk.example/"


def test_a_rival_is_one_entry_and_a_tracking_link_is_not_its_page():
    page = "Plan Hub keeps every agency project, client and deadline in one shared workspace for teams."
    hits = [{"url": "https://links.planhub.example/s/c/F4BlQyr11_ICWcuvupMn5LQwUr6K9PGZh8iPppv7BDqFep", "content": page},
            {"url": "https://planhub.example/product", "content": page},
            {"url": "https://planhub.example.net/", "content": page}]
    quote = "Plan Hub keeps every agency project, client and deadline in one shared workspace for teams."
    out = ms.grounded_candidates([{"name": "Plan Hub", "url": h["url"], "quote": quote} for h in hits], hits,
                                 "https://ourco.example")
    assert [c["url"] for c in out] == ["https://planhub.example/product"]


def test_a_rivals_prices_come_from_its_own_pages_read_whole(monkeypatch):
    monkeypatch.setattr(ms, "_search", lambda query, **k: [
        {"url": "https://planhub.example/compare/planhub-vs-boardly", "content": "Boardly: $10/user/month"},
        {"url": "https://planhub.example/blog/agency-tools", "content": "Tool X is $17 per user"},
        {"url": "https://forum.planhub.example/t/pricing/1", "content": "I pay $13.95/month"},
        {"url": "https://planhub.example/pricing", "content": "Team $15 user/month Learn more"},
        {"url": "https://planhub.example/plans/enterprise", "content": "Enterprise snippet"}])
    monkeypatch.setattr(ms, "_page_text", lambda url, limit=4000: "Team: $15 per user per month, billed yearly."
                        if url.endswith("/pricing") else "")
    out = ms.with_more_pages([{"name": "Plan Hub", "url": "https://planhub.example/"},
                              {"name": "Work Desk", "url": "https://workdesk.example/", "more_pages": [{"url": "x"}]}])
    assert out[0]["more_pages"] == [
        {"url": "https://planhub.example/pricing", "content": "Team: $15 per user per month, billed yearly."},
        {"url": "https://planhub.example/plans/enterprise", "content": "Enterprise snippet"}]
    assert out[1]["more_pages"] == [{"url": "x"}]                      # read directly, not searched again


def test_the_analysis_is_told_the_founders_rivals_come_first_and_how_a_price_is_written():
    rules = ms._DOCUMENT_RULES["competitor_analysis"] if hasattr(ms, "_DOCUMENT_RULES") else next(
        v for v in vars(ms).values() if isinstance(v, dict) and "competitor_analysis" in v
        and isinstance(v["competitor_analysis"], str) and v["competitor_analysis"].startswith("COMPETITOR ANALYSIS"))[
        "competitor_analysis"]
    assert '"named by the founder" comes first and is never left out' in rules
    assert "a figure on a page comparing several products may be another product's" in rules
    assert "the unit (per user, per seat or flat) and the billing (monthly or yearly)" in rules
    assert "never about which channels our own marketing team covers" in rules
