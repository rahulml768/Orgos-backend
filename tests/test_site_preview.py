"""The homepage's website preview: what it reads, what it checks, and what it refuses."""

import httpx

from app.api.v1 import site_preview_controller as ctl
from app.services.company import site_preview_service as sp


def _page(**kw):
    return {"success": True, "url": "https://acme.com/", "title": "Acme - invoicing for plumbers",
            "description": "Acme sends invoices for plumbing businesses and chases the late ones for you, "
                           "so you get paid without the phone calls.",
            "headings": ["Get paid faster"], "text_blocks": ["word " * 200], **kw}


def _fake_web(monkeypatch, page, robots="", llms=""):
    reads = []

    def read_site(url, max_blocks=30, headers=None):
        reads.append((url, headers))
        return page

    def get_public(url, limit, timeout=15, headers=None):
        body = robots if url.endswith("/robots.txt") else llms
        return httpx.Response(200 if body else 404, text=body)

    monkeypatch.setattr(sp.site_reader, "read_site", read_site)
    monkeypatch.setattr(sp.site_reader, "get_public", get_public)
    monkeypatch.setattr("app.services.departments.marketing_setup.ask_json", lambda prompt, tokens=0: {
        "name": "Acme", "sells": "Invoicing for plumbers", "audience": "plumbing businesses",
        "plan": {"reese": "Add an llms.txt", "blake": '"How plumbers get paid faster"',
                 "quinn": "Post a payment-day tip on LinkedIn", "sales-casey": "Reach plumbing firms"}})
    sp._cache.clear()
    sp._pages.clear()
    return reads


def test_a_site_reads_into_checks_and_a_plan_from_four_named_people(monkeypatch):
    _fake_web(monkeypatch, _page(), robots="User-agent: GPTBot\nDisallow: /\n\nUser-agent: OAI-SearchBot\nDisallow: /")
    r = sp.preview("https://www.Acme.com/pricing")
    assert r["domain"] == "acme.com" and r["name"] == "Acme"
    checks = {c["id"]: c for c in r["checks"]}
    assert checks["title"]["ok"] and checks["description"]["ok"] and checks["no_js"]["ok"]
    # One engine, named once, even though two of its crawlers are blocked.
    assert not checks["ai_crawlers"]["ok"] and checks["ai_crawlers"]["note"].count("ChatGPT") == 1
    assert not checks["llms_txt"]["ok"]
    assert [p["slug"] for p in r["plan"]] == ["reese", "blake", "quinn", "sales-casey"]


def test_long_descriptions_and_script_only_pages_are_flagged(monkeypatch):
    _fake_web(monkeypatch, _page(description="x" * 219, text_blocks=[], headings=[]))
    checks = {c["id"]: c for c in sp.preview("acme.com")["checks"]}
    assert not checks["description"]["ok"] and "219" in checks["description"]["note"]
    assert not checks["no_js"]["ok"]


def test_a_refusing_site_is_asked_once_more_by_a_named_bot_and_never_as_a_browser(monkeypatch):
    reads = _fake_web(monkeypatch, {"success": False, "error": "https://acme.com returned 403"})
    r = sp.preview("acme.com")
    assert "could not read acme.com" in r["error"]
    agents = [(h or {}).get("User-Agent", "") for _, h in reads]
    assert agents[0] == "" and "AgentraResearchBot" in agents[1]
    assert not any("Chrome" in a for a in agents)


def test_addresses_that_are_not_websites_never_reach_the_network(monkeypatch):
    reads = _fake_web(monkeypatch, _page())
    for bad in ("", "localhost", "not a site", "http://localhost:8000"):
        assert "error" in sp.preview(bad)
    assert reads == []


def test_a_site_read_today_is_served_from_the_cache_but_a_failed_plan_is_not_kept(monkeypatch):
    reads = _fake_web(monkeypatch, _page())
    sp.preview("acme.com")
    sp.preview("acme.com")
    assert len(reads) == 1
    monkeypatch.setattr("app.services.departments.marketing_setup.ask_json", lambda prompt, tokens=0: {})
    sp._cache.clear()
    sp._pages.clear()
    sp.preview("acme.com")
    assert "acme.com" not in sp._cache


def test_each_visitor_and_everyone_together_have_a_ceiling(monkeypatch):
    monkeypatch.setattr(ctl, "_by_ip", {})
    monkeypatch.setattr(ctl, "_all", [])
    assert all(ctl._over_limit("1.1.1.1") is None for _ in range(ctl._PER_IP_PER_HOUR))
    assert "Sign up" in ctl._over_limit("1.1.1.1")
    already = ctl._PER_IP_PER_HOUR
    monkeypatch.setattr(ctl, "_PER_IP_PER_HOUR", 10_000)
    for i in range(ctl._ALL_PER_HOUR - already):
        assert ctl._over_limit(f"10.0.{i // 250}.{i % 250}") is None
    assert "A lot of people" in ctl._over_limit("2.2.2.2")


def test_the_first_post_never_carries_a_number_their_page_does_not(monkeypatch):
    page_text = "Acme sends invoices for 2,000 plumbing firms"
    ok = {"channel": "LinkedIn", "text": "We send invoices for 2,000 plumbing firms. " + "word " * 30}
    made_up = {"channel": "LinkedIn", "text": "We cut late payments by 40% for plumbers. " + "word " * 30}
    assert sp._grounded_post(ok, page_text)["text"].startswith("We send")
    assert sp._grounded_post(made_up, page_text) is None
    assert sp._grounded_post({"text": "too short"}, page_text) is None


def test_the_card_takes_their_logo_and_colour_but_not_a_colour_that_would_vanish():
    page = {"image_candidates": [
        {"url": "https://acme.com/favicon.ico", "source": "site icon"},
        {"url": "https://acme.com/apple-touch-icon.png", "source": "site icon"},
        {"url": "http://acme.com/insecure.png", "source": "site icon"}],
        "theme_color": "#1D4ED8", "site_name": "Acme"}
    b = sp._brand(page, "https://acme.com")
    assert b["logo"] == "https://acme.com/apple-touch-icon.png" and b["color"] == "#1d4ed8"
    assert sp._brand({"theme_color": "#ffffff"}, "https://acme.com") == {
        "logo": "https://acme.com/favicon.ico", "color": "", "site_name": ""}


def test_a_missing_llms_txt_is_shown_as_optional_and_never_handed_to_reese_as_a_problem(monkeypatch):
    prompts = []
    _fake_web(monkeypatch, _page())
    monkeypatch.setattr("app.services.departments.marketing_setup.ask_json",
                        lambda prompt, tokens=0: prompts.append(prompt) or {"plan": {"reese": "x"}})
    llms = {c["id"]: c for c in sp.preview("acme.com")["checks"]}["llms_txt"]
    assert llms["optional"] and not llms["ok"] and "Optional" in llms["note"]
    assert "Problems found on the site: none" in prompts[0]


def test_with_a_post_drafted_quinns_line_says_it_waits_for_approval_instead_of_asking_again(monkeypatch):
    _fake_web(monkeypatch, _page())
    monkeypatch.setattr("app.services.departments.marketing_setup.ask_json", lambda prompt, tokens=0: {
        "plan": {"quinn": "Create a LinkedIn post about invoicing", "reese": "x"},
        "first_post": {"channel": "LinkedIn", "text": "We send invoices for plumbing businesses. " + "word " * 30}})
    quinn = next(p for p in sp.preview("acme.com")["plan"] if p["slug"] == "quinn")
    assert quinn["ready"] and "waiting for your approval" in quinn["task"]


def test_the_rest_of_the_team_comes_back_in_roster_order_without_empty_or_runaway_lines(monkeypatch):
    _fake_web(monkeypatch, _page())
    monkeypatch.setattr("app.services.departments.marketing_setup.ask_json", lambda prompt, tokens=0: {
        "plan": {"reese": "x"},
        "also": {"noa": "Track invoice reminders sent", "taylor": "Own the plumbing niche this month",
                 "jordan": "", "elliot": "word " * 60, "nobody": "ignored"}})
    also = sp.preview("acme.com")["also"]
    assert [a["slug"] for a in also] == ["taylor", "noa"]


PAGE = ("Allbirds. Free ground shipping on orders over $100. Shipping can take up to 30 days. "
        "Our All-Weather line blends merino wool and eucalyptus. Members get 20 points per order.")


def test_a_commercial_claim_stays_only_with_the_pages_own_words_and_delays_never_appear():
    facts = sp._verified_facts([
        {"claim": "Free shipping over $100", "quote": "Free ground shipping on orders over $100"},
        {"claim": "20% off today", "quote": "20% off everything today"},          # not on the page
    ], PAGE, "https://allbirds.com/")
    assert [f["claim"] for f in facts] == ["Free shipping over $100"]
    post = sp._grounded_post({"channel": "Instagram", "text": (
        "Meet the All-Weather line, made from merino wool and eucalyptus for every season. "
        "Free ground shipping on orders over $100 means you can try a pair today. "
        "Shipping can take up to 30 days, so order early. "
        "Members also get 20 points with a special discount on every order. "
        "Comfort that comes from nature, made for the rain and the sun alike #Allbirds")}, PAGE, facts)
    assert "Free ground shipping on orders over $100" in post["text"]
    assert "30 days" not in post["text"]                 # negative, cut although on the page
    assert "discount" not in post["text"]                # a claim no verified quote backs
    assert post["facts"] == [facts[0]] and post["facts"][0]["source"] == "https://allbirds.com/"


def test_only_the_sites_own_photos_are_offered_for_the_creative():
    page = {"image_candidates": [
        {"url": "https://allbirds.com/og-share.jpg", "source": "og:image"},
        {"url": "https://allbirds.com/favicon.png", "source": "site icon"},
        {"url": "https://allbirds.com/logo-dark.png", "source": "page image"},
        {"url": "http://allbirds.com/insecure.jpg", "source": "page image"},
        {"url": "https://cdn.allbirds.com/shoe.webp?w=800", "source": "page image"},
        {"url": "https://allbirds.com/visa.svg", "source": "page image"}]}
    assert sp._creative_images(page) == ["https://allbirds.com/og-share.jpg",
                                         "https://cdn.allbirds.com/shoe.webp?w=800"]


def test_a_sentence_mixing_a_verified_offer_with_an_unverified_one_is_cut():
    facts = sp._verified_facts([{"claim": "Free shipping over $100",
                                 "quote": "Free ground shipping on orders over $100"}], PAGE, "https://allbirds.com/")
    post = sp._grounded_post({"channel": "Instagram", "text": (
        "Meet the All-Weather line, made from merino wool and eucalyptus for every season and every walk. "
        "Enjoy free ground shipping on orders over $100 and free returns. "
        "Comfort that comes from nature, made for the rain and the sun alike #Allbirds")}, PAGE, facts)
    assert "returns" not in post["text"]


def test_thumbnail_sizes_are_asked_for_large():
    page = {"image_candidates": [{"url": "https://shop.com/cdn/shop/files/a.png?v=1&width=300", "source": "page image"},
                                 {"url": "https://img.com/b.jpg?w=2000", "source": "page image"}]}
    assert sp._creative_images(page) == ["https://shop.com/cdn/shop/files/a.png?v=1&width=1080",
                                         "https://img.com/b.jpg?w=2000"]


def test_choosing_a_goal_re_plans_from_the_same_read_of_the_site(monkeypatch):
    reads = _fake_web(monkeypatch, _page())
    prompts = []
    monkeypatch.setattr("app.services.departments.marketing_setup.ask_json", lambda prompt, tokens=0: (
        prompts.append(prompt) or {"goal": "Generate qualified leads", "plan": {"reese": "x"},
                                   "why": {"marketing": "Guides bring buyers in", "sales": ""}}))
    first = sp.preview("acme.com")
    leads = sp.preview("acme.com", focus="Generate qualified leads <script>")
    assert len(reads) == 1                                   # the site was read once
    assert "Generate qualified leads script" in prompts[1] and leads["focus"] == "Generate qualified leads script"
    assert leads["why"] == {"marketing": "Guides bring buyers in"}
    assert sp.cached("acme.com") is first and sp.cached("acme.com", "Generate qualified leads script") is leads


def test_logos_flat_graphics_and_cutouts_are_not_offered_as_post_photos(monkeypatch):
    import random
    from PIL import Image
    rnd = random.Random(1)

    def photo(w, h):
        img = Image.new("RGB", (w, h))
        img.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(w * h)])
        return img

    logo = Image.new("RGBA", (900, 240), (0, 0, 0, 0))                   # wide and see-through
    flat = Image.new("RGB", (1920, 800), (20, 40, 90))                   # a hero background
    cutout = Image.new("RGBA", (800, 800), (0, 0, 0, 0))                 # mostly clear, few colours
    cutout.paste((200, 30, 30, 255), (300, 300, 500, 500))
    pictures = {"logo": logo, "flat": flat, "cutout": cutout, "small": photo(300, 200),
                "photo": photo(800, 600)}
    monkeypatch.setattr("app.services.analytics.site_reader.load_image", lambda url: pictures.get(url))
    assert [u for u in pictures if sp._usable_photo(u)] == ["photo"]
    assert not sp._usable_photo("missing")


def test_a_photo_is_described_by_its_alt_text_or_else_its_file_name():
    page = {"image_candidates": [{"url": "https://shop.com/a.jpg?w=300", "alt": "Tata Sierra EV front view"}]}
    assert sp.photo_hint("https://shop.com/a.jpg?w=1080", page) == "Tata Sierra EV front view"
    url = ("https://cab.com/_next/image?url=https%3A%2F%2Fimg.cab.com%2Fcms%2F"
           "RE_Himalayan_750_Specifications_Engine_Weight_3_2b42585ded.png&w=1920&q=90")
    assert sp.photo_hint(url, {}) == "RE Himalayan Specifications Engine Weight"
    assert sp.photo_hint("https://x.com/9f5ba943.jpg", {}) == "no description"


def test_the_photo_the_post_is_about_goes_first_and_none_means_no_fit(monkeypatch):
    _fake_web(monkeypatch, _page())
    pics = ["https://acme.com/van.jpg", "https://acme.com/team-photo.jpg", "https://acme.com/office.jpg"]
    monkeypatch.setattr(sp, "_photos", lambda page: list(pics))
    prompts = []
    post = {"channel": "LinkedIn", "text": "We send invoices for plumbing businesses so they get paid. " + "word " * 20}
    monkeypatch.setattr("app.services.departments.marketing_setup.ask_json", lambda prompt, tokens=0: (
        prompts.append(prompt) or {"plan": {"reese": "x"}, "first_post": {**post, "photo": 2}}))
    r = sp.preview("acme.com")
    assert r["images"][0] == "https://acme.com/office.jpg" and r["image_fits"]
    assert "2: office" in prompts[0] and "1: team" in prompts[0]

    sp._cache.clear()
    monkeypatch.setattr("app.services.departments.marketing_setup.ask_json", lambda prompt, tokens=0: {
        "plan": {"reese": "x"}, "first_post": {**post, "photo": -1}})
    r = sp.preview("acme.com")
    assert r["images"] == pics and r["image_fits"] is False


def test_the_preview_draws_no_team_leads_and_never_asks_for_them(monkeypatch):
    # Marketing has no team leads now: Taylor hands work to the specialists directly.
    _fake_web(monkeypatch, _page())
    prompts = []
    monkeypatch.setattr("app.services.departments.marketing_setup.ask_json", lambda prompt, tokens=0: (
        prompts.append(prompt) or {"plan": {"reese": "x"}, "leads": {"sienna": "Win 'plumbing invoicing'"}}))
    result = sp.preview("acme.com")
    assert "leads" not in result and "sienna" not in str(result).lower()
    assert not any("sienna" in p.lower() or '"leads"' in p for p in prompts)


def test_the_goal_comes_with_a_sane_monthly_target_or_none():
    assert sp._target({"number": "30", "unit": "qualified leads", "audience": ["Agencies", "Founders & ops leads", "", "x", "y"]}) == {
        "number": 30, "unit": "qualified leads", "audience": ["Agencies", "Founders & ops leads", "x"], "basis": ""}
    assert sp._target({"number": 0, "unit": "leads"}) is None
    assert sp._target({"number": 50000, "unit": "leads"}) is None
    assert sp._target({"number": 20}) is None
    assert sp._target("thirty") is None


def test_the_picture_headline_is_short_and_held_to_the_posts_rules():
    page = "Acme sends invoices for plumbing businesses and chases overdue ones"
    body = "We send invoices for plumbing businesses and chase the overdue ones, so you get paid on time."
    ok = sp._grounded_post({"text": body, "headline": "Get paid without chasing"}, page)
    assert ok["headline"] == "Get paid without chasing"
    for bad in ("Plumbers get paid 40 days faster", "Free trial for every plumbing business today",
                "One two three four five six seven eight nine"):
        assert sp._grounded_post({"text": body, "headline": bad}, page)["headline"] == ""


def test_the_targets_basis_is_activity_never_a_promised_rate():
    t = sp._target({"number": 30, "unit": "qualified leads", "basis": "3 posts a week and 100 outreach emails a month"})
    assert t["basis"].startswith("3 posts")
    assert sp._target({"number": 30, "unit": "leads", "basis": "100 emails at a 5% reply rate"})["basis"] == ""


def test_a_number_in_the_shops_own_web_address_is_not_a_claim():
    page = "Two Girls Garage. Premium automotive parts supplier in Cincinnati"
    body = ("Struggling to find reliable parts for your vehicle? Our premium automotive parts are "
            "built to fit and perform. Shop directly at 2girlsgarage.com. #AutoParts")
    assert sp._grounded_post({"text": body}, page)["text"].endswith("#AutoParts")
    # A figure outside the address still has to be on the page.
    assert sp._grounded_post({"text": body + " Over 500 parts in stock."}, page) is None


def test_a_page_built_in_the_browser_borrows_its_own_indexed_words_and_only_its_own(monkeypatch):
    searched = []

    def search(q, **kw):
        searched.append((q, kw.get("include_domains")))
        return [{"url": "https://acme.com/parts", "content": "Brake pads, filters and suspension kits for everyday drivers"},
                {"url": "https://othershop.com/x", "content": "Not acme's words"}]

    monkeypatch.setattr("app.core.tavily_client.web_search", search)
    thin = {"text_blocks": ["Shop today"], "title": "Acme"}
    got = sp._with_indexed_text(thin, "acme.com")
    assert got["text_blocks"] == ["Shop today", "Brake pads, filters and suspension kits for everyday drivers"]
    assert searched == [("acme.com", ["acme.com"])]

    full = {"text_blocks": ["word " * 150]}
    assert sp._with_indexed_text(full, "acme.com") is full and len(searched) == 1


def test_a_logo_named_only_by_its_alt_text_is_not_offered_as_a_photo():
    page = {"title": "Premium Auto Parts Supplier Cincinnati, OH | Two Girls Garage",
            "url": "https://2girlsgarage.com/", "image_candidates": [
                {"url": "https://2girlsgarage.com/_next/image?url=%2F2ggnano_nobg.png&w=3840", "source": "page image", "alt": "Two Girls Garage LLC"},
                {"url": "https://2girlsgarage.com/mark.png", "source": "page image", "alt": "Company logo"},
                {"url": "https://2girlsgarage.com/hero.jpg", "source": "page image", "alt": "Premium auto parts"},
                {"url": "https://2girlsgarage.com/brakes.jpg", "source": "page image", "alt": "Brake pads on a workbench"},
                {"url": "https://2girlsgarage.com/shop.jpg", "source": "page image"}]}
    assert sp._creative_images(page) == ["https://2girlsgarage.com/hero.jpg", "https://2girlsgarage.com/brakes.jpg",
                                         "https://2girlsgarage.com/shop.jpg"]


def test_a_word_that_is_only_part_of_the_domain_does_not_make_a_photo_a_logo():
    page = {"title": "New Cars and Bikes in India", "url": "https://www.carandbike.com/"}
    assert not sp._is_brand_mark("Bike", page)
    assert sp._is_brand_mark("carandbike", page)
    assert sp._is_brand_mark("Car and Bike", page)
    assert not sp._is_brand_mark("", page)
