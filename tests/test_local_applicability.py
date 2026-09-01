"""Local SEO is graded only for a business that serves a place."""

from app.services.seo.seo_report_builder import build_seo_audit_bundle


def _facts(**local):
    return {
        "pages_checked": 1, "robots": {"exists": True},
        "sitemap": {"reachable": True, "url_count": 3},
        "local_signals": local, "contact": {},
        "pages": [{"url": "https://x.com/", "status": 200, "title": "X Product",
                   "title_length": 9, "meta_description": "d", "meta_description_length": 1,
                   "h1_count": 1, "h2_count": 2, "word_count": 500,
                   "jsonld_types": ["Organization"], "canonical": "https://x.com/"}],
        "duplicate_titles": [], "duplicate_descriptions": [],
    }


def _cats(facts):
    return {c["id"]: c for c in
            build_seo_audit_bundle("https://x.com/", facts, None, [])["executive_preview"]["categories"]}


def test_a_global_saas_is_not_graded_on_local_seo():
    """No phone, no address, no map, no LocalBusiness schema and no geo in any title: the
    site has answered the question. Scoring it 40/100 reads as a failing grade on something
    it never set out to do."""
    cats = _cats(_facts())
    assert cats["local"]["score"] is None
    assert cats["local"]["status"] == "Not measured"


def test_it_is_not_told_to_put_a_city_in_its_titles():
    """A global product narrowing its own titles to satisfy a check that was never about
    it."""
    issues = build_seo_audit_bundle("https://x.com/", _facts(), None, [])["issues"]
    assert not [i for i in issues if "names a location" in i["title"].lower()]


def test_a_business_with_an_address_is_still_graded_and_advised():
    facts = _facts(has_address_hint=True, has_phone=True)
    cats = _cats(facts)
    assert isinstance(cats["local"]["score"], int)

    issues = build_seo_audit_bundle("https://x.com/", facts, None, [])["issues"]
    assert [i for i in issues if "names a location" in i["title"].lower()]


def test_a_single_local_signal_is_enough_to_grade_it():
    for signal in ("has_phone", "has_maps_link", "has_localbusiness_schema",
                   "location_in_titles"):
        assert _cats(_facts(**{signal: True}))["local"]["score"] is not None, signal


def test_an_unmeasured_local_category_cannot_drag_the_headline_down():
    """It used to enter the average as 40, so a global SaaS lost points for not being a
    shop."""
    bundle = build_seo_audit_bundle("https://x.com/", _facts(), None, [])
    cats = bundle["executive_preview"]["categories"]
    scored = [c["score"] for c in cats if c["id"] != "overall" and c["score"] is not None]
    assert bundle["overall"] == round(sum(scored) / len(scored))


def test_the_headline_score_shows_its_own_arithmetic():
    """Asked "how is it 60?" there was no answer anywhere on the page."""
    cats = _cats(_facts())
    steps = cats["overall"]["breakdown"]

    assert steps, "the overall score carries no breakdown"
    assert steps[-1]["running"] == cats["overall"]["score"]
    assert "Mean of" in steps[-1]["label"]
    assert "Local SEO" in steps[-1]["label"]        # names what it left out
    contributors = [s["running"] for s in steps[:-1]]
    assert round(sum(contributors) / len(contributors)) == steps[-1]["running"]


def test_the_page_table_shows_the_issues_that_produced_the_score():
    """The Issues column tested three things - a missing meta description, an H1 count that
    is not one, a title under 20 characters - so a site clear of all three showed a dash on
    every row while the section scored 59 and listed real problems underneath."""
    facts = _facts()
    facts["pages"] = [
        {"url": "https://x.com/", "status": 200, "title": "A Perfectly Fine Title Here",
         "title_length": 26, "meta_description": "d", "meta_description_length": 1,
         "h1_count": 1, "h2_count": 2, "word_count": 500, "img_count": 35,
         "img_with_alt": 0, "jsonld_types": ["Organization"], "canonical": "https://x.com/"},
    ]
    bundle = build_seo_audit_bundle("https://x.com/", facts, None, [])
    rows = (bundle["deep_dive_preview"].get("tables") or {}).get("onpage_table") or []

    assert rows, "no on-page table produced"
    named = [r for r in rows if r["issues"] != "—"]
    assert named, "every row showed a dash while the section scored below 100"
    # And what it names is a finding that actually applies to that page.
    titles = {i["title"] for i in bundle["issues"]}
    for r in named:
        for shown in r["issues"].split("; "):
            if shown in ("Missing meta description", "Short title") or shown.startswith("H1 count"):
                continue
            assert shown in titles, shown


def test_a_clean_page_still_shows_a_dash():
    facts = _facts()
    facts["pages"] = [
        {"url": "https://x.com/", "status": 200,
         "title": "A Perfectly Fine Title Of A Sensible Length",   # inside 30-65
         "title_length": 42, "meta_description": "d", "meta_description_length": 1,
         "h1_count": 1, "h2_count": 2, "h3_count": 1, "word_count": 900,
         "img_count": 2, "img_with_alt": 2, "internal_links": 10,
         "jsonld_types": ["Organization", "BreadcrumbList"], "canonical": "https://x.com/",
         "has_breadcrumb": True, "has_visible_date": True, "og_title": "t",
         "og_image": "i", "twitter_card": "summary"},
    ]
    rows = ((build_seo_audit_bundle("https://x.com/", facts, None, [])["deep_dive_preview"]
             .get("tables") or {}).get("onpage_table") or [])
    assert rows[0]["issues"] == "—"
