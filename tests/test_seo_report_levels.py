"""Two-level SEO audit bundle: honest scores + exclusive issue ownership."""

from app.services.seo.seo_report_builder import (
    build_seo_audit_bundle,
    _normalize_issue_category,
    _dedupe_issues,
)


def _facts():
    return {
        "pages_checked": 2,
        "robots": {"exists": True},
        "sitemap": {"reachable": True, "url_count": 10},
        "pages": [
            {
                "url": "https://example.com/",
                "status": 200,
                "title": "Example",
                "title_length": 7,
                "meta_description": "Hello",
                "meta_description_length": 5,
                "h1_count": 1,
                "h2_count": 3,
                "h3_count": 0,
                "img_count": 2,
                "img_with_alt": 2,
                "internal_links": 8,
                "external_links": 1,
                "word_count": 400,
                "jsonld_types": ["Organization"],
                "og_title": "Example",
                "og_image": "https://example.com/og.png",
                "twitter_card": "summary",
                "canonical": "https://example.com/",
            },
            {
                "url": "https://example.com/thin",
                "status": 200,
                "title": "Thin",
                "title_length": 4,
                "meta_description": "Thin page",
                "meta_description_length": 9,
                "h1_count": 1,
                "h2_count": 1,
                "word_count": 120,
                "jsonld_types": ["Organization"],
                "og_title": "Thin",
                "og_image": "https://example.com/og.png",
                "twitter_card": "summary",
                "canonical": "https://example.com/thin",
            },
        ],
        "duplicate_titles": [],
        "duplicate_descriptions": [],
    }


def test_executive_and_deep_dive_from_same_bundle():
    issues = [{
        "category": "Technical",
        "issue": "Slow LCP on homepage",
        "severity": "critical",
        "recommendation": "Preload the hero image",
        "impact": "Hurts Core Web Vitals and rankings",
    }]
    bundle = build_seo_audit_bundle("https://example.com/", _facts(), None, issues)

    assert bundle["overall"] > 0
    assert bundle["executive_preview"]["variant"] == "seo_executive"
    assert bundle["deep_dive_preview"]["variant"] == "seo_deep_dive"
    assert bundle["executive_preview"]["deep_dive_available"] is True
    assert bundle["executive_preview"]["categories"]
    assert any(c.get("present") is not None for c in bundle["executive_preview"]["categories"])
    assert bundle["executive_preview"].get("long_term_wins") is not None
    assert bundle["executive_spec"]["report_variant"] == "seo_executive"
    assert bundle["deep_dive_spec"]["report_variant"] == "seo_deep_dive"
    assert bundle["executive_spec"].get("preview", {}).get("variant") == "seo_executive"
    assert bundle["deep_dive_spec"].get("preview", {}).get("variant") == "seo_deep_dive"
    assert bundle["deep_dive_spec"].get("psi") is None
    assert len(bundle["issues"]) >= 1
    assert bundle["executive_preview"]["top_critical"]
    from app.services.seo.seo_report_html import render_seo_monday_html
    executive_html = render_seo_monday_html(bundle["executive_spec"])
    assert "Report Sections" in executive_html
    assert "What was verified" in executive_html
    assert "Findings" in executive_html


def test_monday_html_has_cwv_and_issue_cards():
    from app.services.seo.seo_report_html import render_seo_monday_html

    psi = {
        "strategy": "mobile",
        "lcp": "4.2 s",
        "fcp": "4.0 s",
        "cls": "0.18",
        "ttfb": "2.2 s",
        "field_lcp_ms": 4200,
        "field_cls": 18,
        "field_inp_ms": 280,
        "desktop": {
            "lcp": "2.2 s",
            "cls": "0.25",
            "ttfb": "1.2 s",
            "inp": "63 ms",
        },
    }
    issues = [{
        "category": "Schema",
        "issue": "LocalBusiness Schema — Missing",
        "severity": "critical",
        "recommendation": "Add ProfessionalService JSON-LD",
        "impact": "Local pack eligibility",
    }]
    bundle = build_seo_audit_bundle("https://example.com/", _facts(), psi, issues)
    html = render_seo_monday_html(bundle["deep_dive_spec"])
    assert "Core Web Vitals" in html
    assert "icard" in html
    # The fix and the affected URLs moved behind "Show technical details" so the founder's
    # half of the card is the verdict alone - they still have to reach the reader.
    assert "Show technical details" in html
    assert "Add ProfessionalService JSON-LD" in html
    assert "Local pack eligibility" in html
    assert "4.2" in html
    assert "🖥️ DESKTOP" in html
    assert "Report Sections" in html
    assert "Code Fix Reference" in html
    assert "Schema / Structured Data" in html or "Structured Data" in html
    assert "Off-Page SEO" in html
    assert "Local SEO" in html
    assert "Keyword Targeting" in html
    assert "SEO Best-Practice Readiness" in html   # named for what it measures
    # Honest: do not invent DA numbers
    assert "Domain Authority" in html
    assert "Not measured" in html


def test_overall_matches_category_average_not_inflated_lighthouse():
    """Overall must follow Monday category scores, not raw PSI SEO/A11y chips."""
    psi = {
        "performance_score": 89,
        "accessibility_score": 100,
        "seo_score": 100,
        "best_practices_score": 100,
        "lcp": "2.9 s",
        "top_opportunities": [
            {"issue": "Unused CSS", "detail": "Remove unused rules", "savings_ms": 150},
        ],
    }
    issues = [
        {"category": "Content", "issue": "Thin content on some pages",
         "severity": "warning", "recommendation": "Expand copy", "impact": "Depth"},
        {"category": "Structured Data",
         "issue": "Article pages lack BreadcrumbList schema markup",
         "severity": "info", "recommendation": "Add JSON-LD", "impact": "Rich results"},
        {"category": "International SEO",
         "issue": "No hreflang annotations for targeting US, India, and Europe markets",
         "severity": "info", "recommendation": "Add hreflang", "impact": "Intl"},
    ]
    bundle = build_seo_audit_bundle("https://example.com/", _facts(), psi, issues)
    cats = {c["id"]: c for c in bundle["executive_preview"]["categories"]}

    assert cats["content"]["score"] <= 60
    assert cats["overall"]["score"] == bundle["overall"]
    # Inflated old path averaged PSI SEO/A11y (~98). Honest path must be lower.
    assert bundle["overall"] < 95
    # Breadcrumb appears once under Technical, not also On-Page + AI.
    breadcrumb_homes = [
        cid for cid, cat in cats.items()
        if cid != "overall"
        and any("breadcrumb" in (i.get("title") or "").lower() for i in (cat.get("issues") or []))
    ]
    assert breadcrumb_homes == ["schema"]
    # Invented multi-market hreflang dropped without locale evidence.
    all_titles = " ".join(i["title"].lower() for i in bundle["issues"])
    assert "india" not in all_titles
    assert "europe" not in all_titles
    # LCP / unused CSS owned by performance only.
    assert any("lcp" in (i.get("title") or "").lower() for i in cats["performance"]["issues"])
    assert not any("lcp" in (i.get("title") or "").lower() for i in cats["content"]["issues"])
    # Monday 10-section strip present
    monday_ids = {"technical", "onpage", "content", "schema", "social", "offpage",
                  "performance", "local", "keyword", "competitor"}
    assert monday_ids.issubset(set(cats.keys()))


def test_normalize_issue_category_is_exclusive():
    assert _normalize_issue_category("Structured Data", "BreadcrumbList schema") == "schema"
    assert _normalize_issue_category("Content", "LCP is 2.9 seconds") == "performance"
    assert _normalize_issue_category("AI SEO", "Missing FAQPage schema") == "schema"
    assert _normalize_issue_category("Local", "LocalBusiness schema missing") == "local"


def test_dedupe_collapses_repeated_lcp():
    rows = _dedupe_issues([
        {"title": "LCP 2.9 s", "severity": "info"},
        {"title": "Largest Contentful Paint (LCP) is 2.9 seconds", "severity": "warning"},
    ])
    assert len(rows) == 1
    assert rows[0]["severity"] == "warning"


def test_audit_turns_do_not_auto_publish_deep_dive():
    from app.agents.marketing.seo_specialist import SeoSpecialist

    assert SeoSpecialist._audit_turn_mode(
        "Create a full SEO audit report for https://example.com"
    ) == "executive"
    assert SeoSpecialist._audit_turn_mode(
        "Yes, show the Deep Dive report"
    ) == "deep"
    # A named narrow audit stays narrow. This used to be enforced by _audit_turn_mode
    # returning None for a hand-written list of phrases - which recognised the request and
    # then let it fall through to general scoping, so "technical seo audit" came back with a
    # technical audit AND a full executive report. The decision belongs where the tools are
    # chosen, and reads the request against the toolkit's own names.
    tools = SeoSpecialist._extra_tools(SeoSpecialist.__new__(SeoSpecialist))
    scoped = SeoSpecialist._scope_tools(
        SeoSpecialist.__new__(SeoSpecialist), tools, "Run a technical SEO audit")
    assert [t["function"]["name"] for t in scoped] == ["technical_seo_audit"]


def test_gsc_site_hint_never_falls_back_to_unrelated_property():
    from app.services.analytics.analytics_reports_service import AnalyticsReportsService

    body = {
        "siteEntry": [
            {"siteUrl": "sc-domain:agentra.live", "permissionLevel": "siteOwner"},
            {"siteUrl": "https://example.com/", "permissionLevel": "siteFullUser"},
        ]
    }
    assert AnalyticsReportsService._pick_site(body, "https://example.com/page") == "https://example.com/"
    assert AnalyticsReportsService._pick_site(body, "https://nucleoanalytics.com/") is None
    assert AnalyticsReportsService._pick_site(body, None) == "sc-domain:agentra.live"


def test_fact_issues_make_deep_dive_evidence_rich():
    facts = _facts()
    facts["sitemap"].update({
        "lastmods_build_generated": True,
        "lastmod_count": 10,
        "lastmod_unique_count": 1,
        "lastmod_span_seconds": 0.0,
    })
    facts["pages"][0].update({
        "meta_description": "",
        "meta_description_length": 0,
        "img_count": 4,
        "img_with_alt": 1,
        "has_breadcrumb": False,
        "h1_text": "Example",
    })
    facts["pages"][1].update({
        "has_breadcrumb": False,
        "h1_text": "Thin",
    })

    bundle = build_seo_audit_bundle("https://example.com/", facts, None, [])
    titles = " ".join(i["title"].lower() for i in bundle["issues"])

    assert "meta descriptions missing" in titles
    assert "images missing" in titles
    assert "thin content" in titles
    assert "lastmod" in titles
    assert len(bundle["issues"]) >= 7


def test_build_stamped_lastmods_are_flagged_even_when_not_identical():
    """A generator stamping each URL as it writes yields timestamps a millisecond apart.

    They are not identical, so the old equality test passed them, and 222 pages that
    were never edited looked freshly updated to a crawler. What gives it away is the
    span: every date landing inside the same second is one build, not 222 edits.
    """
    from app.services.seo.seo_audit_service import _lastmod_span_seconds

    build_run = ["2026-07-31T06:15:47.420Z", "2026-07-31T06:15:47.421Z"]
    assert _lastmod_span_seconds(build_run) < 1
    assert len(set(build_run)) > 1          # would have escaped an identical-value check

    facts = _facts()
    facts["sitemap"].update({
        "url_count": 222,
        "lastmod_count": 222,
        "lastmod_unique_count": 2,
        "lastmod_span_seconds": 0.001,
        "lastmods_build_generated": True,
        "all_lastmods_identical": False,
    })
    bundle = build_seo_audit_bundle("https://example.com/", facts, None, [])
    lastmod = next(i for i in bundle["issues"] if "lastmod" in i["title"].lower())
    # The reader is told what was seen, not merely that something is wrong.
    assert "222" in lastmod["title"]
    assert "0s" in (lastmod.get("evidence") or "")


def test_hero_fix_names_the_real_file_and_spares_what_is_already_set():
    """The competitor report this was measured against told a site to add fetchpriority to
    a hero that already had it, and to preload "/hero.webp", a file it does not serve.
    Both are the same failure: advice written without reading the page."""
    facts = _facts()
    facts["tech_stack"] = "Next.js"
    facts["pages"][0].update({
        "hero_image": {"src": "https://example.com/homebgimg/herobg.webp", "alt": "herobg",
                       "has_dimensions": True, "fetchpriority": True, "lazy": False},
        "hero_preloaded": False,
    })
    bundle = build_seo_audit_bundle("https://example.com/", facts, None, [])
    hero = next(i for i in bundle["issues"] if "hero image" in i["title"].lower())

    assert "/homebgimg/herobg.webp" in hero["title"]
    assert "/hero.webp" not in (hero.get("schema_code") or "")   # no placeholder file
    # It must not ask for attributes the tag already carries.
    assert "add fetchpriority" not in hero["recommendation"].lower()
    assert "already set" in (hero.get("schema_code") or "").lower()
    assert "next/image" in hero["recommendation"].lower()        # matches the detected stack


def test_no_hero_finding_when_the_page_is_already_preloading_it():
    facts = _facts()
    facts["pages"][0].update({
        "hero_image": {"src": "https://example.com/hero.avif", "alt": "Team at work",
                       "has_dimensions": True, "fetchpriority": True, "lazy": False},
        "hero_preloaded": True,
    })
    bundle = build_seo_audit_bundle("https://example.com/", facts, None, [])
    assert not [i for i in bundle["issues"] if "not preloaded" in i["title"].lower()]


def test_lazy_loaded_hero_is_critical():
    facts = _facts()
    facts["pages"][0].update({
        "hero_image": {"src": "https://example.com/hero.webp", "alt": "Hero",
                       "has_dimensions": True, "fetchpriority": False, "lazy": True},
        "hero_preloaded": True,
    })
    bundle = build_seo_audit_bundle("https://example.com/", facts, None, [])
    lazy = next(i for i in bundle["issues"] if "lazy" in i["title"].lower())
    assert lazy["severity"] == "critical"


def test_no_hero_preload_advice_when_lighthouse_says_the_lcp_is_text():
    """The crawl can only nominate a candidate - the first non-icon image - and on a real
    site that guess was wrong: the largest paint was a paragraph of hero copy. Preloading
    the image cannot move an LCP it does not own, so the measurement wins over the guess.
    """
    facts = _facts()
    facts["pages"][0].update({
        "hero_image": {"src": "https://example.com/homebgimg/herobg.webp", "alt": "herobg",
                       "has_dimensions": True, "fetchpriority": True, "lazy": False},
        "hero_preloaded": False,
    })
    psi = {"performance_score": 83, "lcp": "2.0 s", "cls": "0.05", "tbt": "40 ms",
           "lcp_element": {"selector": "div.heroText > p", "snippet": '<p style="line">',
                           "node_label": "Example helps businesses grow", "is_image": False}}
    bundle = build_seo_audit_bundle("https://example.com/", facts, psi, [])
    titles = " ".join(i["title"].lower() for i in bundle["issues"])
    assert "not preloaded" not in titles
    assert "text block, not an image" in titles


def test_lighthouse_unsized_count_overrides_the_raw_attribute_count():
    """Counting tags without width/height called 127 images faulty on a site whose
    unsized-images audit passes clean - Lighthouse flags only real layout shift."""
    facts = _facts()
    for p in facts["pages"]:
        p["images_without_dimensions"] = 60
    psi = {"performance_score": 83, "lcp": "2.0 s", "cls": "0.05",
           "tbt": "40 ms", "unsized_images": 0}
    bundle = build_seo_audit_bundle("https://example.com/", facts, psi, [])
    assert not [i for i in bundle["issues"] if "width/height" in i["title"]]


def test_failing_cls_is_reported_with_its_measured_value():
    facts = _facts()
    psi = {"performance_score": 83, "lcp": "2.0 s", "cls": "0.302", "tbt": "40 ms"}
    bundle = build_seo_audit_bundle("https://example.com/", facts, psi, [])
    cls = next(i for i in bundle["issues"] if "cumulative layout shift" in i["title"].lower())
    assert "0.302" in cls["title"]
    assert cls["severity"] == "critical"          # above 0.25 is Poor


def test_passing_vitals_produce_no_vitals_findings():
    facts = _facts()
    psi = {"performance_score": 96, "lcp": "1.2 s", "cls": "0.02", "tbt": "40 ms"}
    bundle = build_seo_audit_bundle("https://example.com/", facts, psi, [])
    titles = " ".join(i["title"].lower() for i in bundle["issues"])
    assert "cumulative layout shift" not in titles
    assert "total blocking time" not in titles
    assert "largest contentful paint (lcp)" not in titles


def test_reconcile_removes_signals_the_measurement_overruled():
    """The model reads the facts and reports what is in them. Leaving an overruled crawl
    guess in place produced a section that advised preloading the hero image directly
    above a note saying the LCP is a paragraph."""
    from app.services.seo.seo_report_builder import reconcile_with_measurement

    facts = _facts()
    facts["pages"][0].update({
        "hero_image": {"src": "https://example.com/herobg.webp", "has_dimensions": True,
                       "fetchpriority": True, "lazy": False},
        "hero_preloaded": False,
        "images_without_dimensions": 60,
    })
    psi = {"lcp_element": {"selector": "div.heroText > p", "snippet": "<p>",
                           "is_image": False}, "unsized_images": 0}

    out = reconcile_with_measurement(facts, psi)
    page = out["pages"][0]
    assert "hero_image" not in page and "hero_preloaded" not in page
    assert "images_without_dimensions" not in page
    # Absent, but with the reason left readable rather than silently dropped.
    assert "Not an image" in page["lcp_element_measured"]
    assert out["unsized_images_measured"].startswith("0")
    assert facts["pages"][0]["hero_preloaded"] is False      # input untouched


def test_reconcile_keeps_the_hero_when_the_lcp_really_is_an_image():
    from app.services.seo.seo_report_builder import reconcile_with_measurement

    facts = _facts()
    facts["pages"][0].update({
        "hero_image": {"src": "https://example.com/hero.webp"}, "hero_preloaded": False,
    })
    out = reconcile_with_measurement(
        facts, {"lcp_element": {"selector": "img.hero", "snippet": "<img>", "is_image": True}})
    assert out["pages"][0]["hero_image"]["src"] == "https://example.com/hero.webp"
    assert out["pages"][0]["hero_preloaded"] is False


def test_reconcile_is_a_noop_without_a_measurement():
    from app.services.seo.seo_report_builder import reconcile_with_measurement

    facts = _facts()
    facts["pages"][0]["hero_preloaded"] = False
    assert reconcile_with_measurement(facts, None)["pages"][0]["hero_preloaded"] is False


def test_field_data_beats_the_lab_run_for_lcp():
    """Two lab runs twenty minutes apart gave 2.0s and 4.5s on the same site, so a report
    built on them says something different every time. CrUX is 28 days of real sessions
    and is what Google ranks on, so it decides the verdict when it exists."""
    facts = _facts()
    psi = {"performance_score": 79, "lcp": "2.4 s", "cls": "0.302", "tbt": "20 ms",
           "field_lcp_ms": 4068, "field_lcp_category": "SLOW", "field_source": "page"}
    bundle = build_seo_audit_bundle("https://example.com/", facts, psi, [])
    lcp = next(i for i in bundle["issues"] if "largest contentful paint (lcp)" in i["title"].lower())

    assert "4.1s" in lcp["title"] and "real users" in lcp["title"]
    assert lcp["severity"] == "critical"            # the lab's 2.4s would only warn
    assert "28 days" in lcp["evidence"]              # the source is named
    assert "2.4 s" in lcp["evidence"]                # lab kept for comparison, not hidden


def test_lab_is_used_and_labelled_when_no_field_data_exists():
    facts = _facts()
    psi = {"performance_score": 60, "lcp": "3.9 s", "cls": "0.05", "tbt": "20 ms"}
    bundle = build_seo_audit_bundle("https://example.com/", facts, psi, [])
    lcp = next(i for i in bundle["issues"] if "largest contentful paint (lcp)" in i["title"].lower())
    assert "real users" not in lcp["title"]
    assert "vary between runs" in lcp["evidence"]


def test_crux_cls_is_normalised_out_of_its_hundredths_encoding():
    """CrUX sends CLS as an integer hundred times the score: 19 means 0.19. Read raw it
    compares as 190x over the 0.1 threshold and every site fails catastrophically."""
    facts = _facts()
    psi = {"performance_score": 79, "lcp": "1.2 s", "cls": "0.30",
           "field_cls": 0.19, "field_cls_category": "AVERAGE"}
    bundle = build_seo_audit_bundle("https://example.com/", facts, psi, [])
    cls = next(i for i in bundle["issues"] if "cumulative layout shift" in i["title"].lower())
    assert "0.19" in cls["title"]
    assert cls["severity"] == "warning"             # 0.19 is Needs Improvement, not Poor


def test_inp_reported_only_when_real_users_produced_it():
    """Lighthouse cannot simulate an interaction, so INP exists only as field data."""
    facts = _facts()
    slow = {"performance_score": 79, "lcp": "1.2 s", "cls": "0.02",
            "field_inp_ms": 430, "field_inp_category": "AVERAGE"}
    bundle = build_seo_audit_bundle("https://example.com/", facts, slow, [])
    inp = next(i for i in bundle["issues"] if "interaction to next paint" in i["title"].lower())
    assert "430ms" in inp["title"]

    quiet = {"performance_score": 79, "lcp": "1.2 s", "cls": "0.02"}
    bundle2 = build_seo_audit_bundle("https://example.com/", facts, quiet, [])
    assert not [i for i in bundle2["issues"] if "interaction to next paint" in i["title"].lower()]


def test_real_edit_history_is_not_flagged():
    """Dates spread over months are genuine, and must not be called build timestamps."""
    from app.services.seo.seo_audit_service import _lastmod_span_seconds

    assert _lastmod_span_seconds(["2024-01-05T10:00:00Z", "2026-07-31T06:15:47Z"]) > 86_400

    facts = _facts()
    facts["sitemap"].update({
        "url_count": 40, "lastmod_count": 40, "lastmod_unique_count": 37,
        "lastmod_span_seconds": 8_000_000.0, "lastmods_build_generated": False,
    })
    bundle = build_seo_audit_bundle("https://example.com/", facts, None, [])
    assert not [i for i in bundle["issues"] if "lastmod" in i["title"].lower()]


# ── Client-rendered copy ────────────────────────────────────────────────────────

def test_hydration_text_recovers_copy_the_markup_does_not_paint():
    """A streaming framework ships most of its copy as JSON in script tags. Counting
    markup alone read a 1,500-word homepage as 279 words and called it thin - a verdict
    about the site that was really a fact about our fetcher. Googlebot renders JS."""
    from app.services.seo.seo_audit_service import _hydration_text, _hydration_words

    html = (
        "<html><body><p>Short server-rendered intro.</p>"
        '<script>self.__next_f.push([1,"'
        'We help you win the race for search visibility with steady organic traffic'
        '"])</script>'
        '<script>self.__next_f.push([1,"'
        'Our team builds custom software that fits your operational workflow exactly'
        '"])</script>'
        "</body></html>"
    )
    visible = "Short server-rendered intro."
    text = _hydration_text(html, visible)
    assert "win the race for search visibility" in text
    assert "custom software that fits" in text
    assert _hydration_words(html, visible) > 15


def test_hydration_ignores_ids_urls_and_css():
    """Script payloads are mostly module ids, class names and URLs. Counting those as
    copy would inflate every page and hide genuinely thin ones."""
    from app.services.seo.seo_audit_service import _hydration_words

    noise = (
        "<html><body><script>"
        '{"src":"https://cdn.example.com/static/chunks/4832-a9f3e21b8c7d.js",'
        '"className":"hero-module__yMfO4W__heroText grid-item flex col gap-4",'
        '"id":"a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4"}'
        "</script></body></html>"
    )
    assert _hydration_words(noise, "") == 0


def test_hydration_does_not_double_count_text_already_in_markup():
    from app.services.seo.seo_audit_service import _hydration_words

    shared = "Nucleo Analytics helps businesses grow through strategic digital marketing"
    html = f"<html><body><p>{shared}</p><script>[1,\"{shared}\"]</script></body></html>"
    assert _hydration_words(html, shared) == 0


def test_static_page_word_count_is_unchanged():
    """A page with no hydration payload must count exactly as before."""
    from app.services.seo.seo_audit_service import _hydration_words

    html = "<html><body><p>" + " ".join(["word"] * 200) + "</p></body></html>"
    assert _hydration_words(html, "") == 0


# ── Ownership: one reporter per measured fact ───────────────────────────────────

def test_model_is_not_given_signals_the_builder_reports_itself():
    """Handed these, the model reported the same fault in different words and different
    numbers - the hero preload twice, and the unsized-image count as both "One image" and
    "127 images" in one section. It also leaked raw field names into the finding text."""
    from app.services.seo.seo_report_builder import facts_for_model

    facts = _facts()
    facts["pages"][0].update({
        "hero_image": {"src": "https://example.com/h.webp"},
        "hero_preloaded": False,
        "images_without_dimensions": 40,
    })
    page = facts_for_model(facts)["pages"][0]
    for withheld in ("hero_image", "hero_preloaded", "images_without_dimensions"):
        assert withheld not in page
    assert page["word_count"] == 400      # judgement material still goes through
    assert "hero_preloaded" in facts["pages"][0]   # input untouched


def test_measured_vital_is_reported_once_by_the_measurement():
    """CLS appeared as "0.302" from the lab beside "0.19 for real users", and for LCP the
    general dedupe kept the model's lab figure over the field-based critical."""
    facts = _facts()
    psi = {"performance_score": 82, "lcp": "2.4 s", "cls": "0.302",
           "field_lcp_ms": 4068, "field_lcp_category": "SLOW", "field_cls": 0.19}
    llm = [
        {"category": "UX", "issue": "Cumulative Layout Shift (CLS) is 0.302, over the 0.1 max",
         "severity": "warning", "recommendation": "Reserve space", "impact": "CLS"},
        {"category": "UX", "issue": "LCP is 2.4 s, caused by font and CSS blocking a paragraph",
         "severity": "critical", "recommendation": "Inline critical CSS", "impact": "LCP"},
        {"category": "UX", "issue": "Unused JavaScript adds ~150 ms on the homepage",
         "severity": "warning", "recommendation": "Code-split", "impact": "TBT"},
    ]
    titles = [i["title"] for i in
              build_seo_audit_bundle("https://example.com/", facts, psi, llm)["issues"]]

    assert sum("cumulative layout shift" in t.lower() for t in titles) == 1
    assert sum(t.lower().startswith("largest contentful paint (lcp)") for t in titles) == 1
    assert any("4.1s for real users" in t for t in titles)      # field figure survived
    assert not any("0.302" in t for t in titles)                # lab duplicate dropped
    assert any("Unused JavaScript" in t for t in titles)        # non-vital finding kept


def test_model_vitals_survive_when_pagespeed_did_not_run():
    """Ownership is only claimed for what was actually measured this run."""
    llm = [{"category": "UX", "issue": "Cumulative Layout Shift looks high on mobile",
            "severity": "warning", "recommendation": "Reserve space", "impact": "CLS"}]
    titles = [i["title"] for i in
              build_seo_audit_bundle("https://example.com/", _facts(), None, llm)["issues"]]
    assert any("cumulative layout shift" in t.lower() for t in titles)


def test_unmeasured_category_is_not_scored_or_averaged():
    """User Experience was given a flat 50 when PageSpeed had not responded - stating an
    assessment nobody made, and dragging the headline grade toward it."""
    bundle = build_seo_audit_bundle("https://example.com/", _facts(), None, [])
    cats = {c["id"]: c for c in bundle["executive_preview"]["categories"]}

    assert cats["performance"]["score"] is None
    assert cats["performance"]["status"] == "Not measured"
    scored = [c["score"] for c in cats.values()
              if c["id"] != "overall" and c["score"] is not None]
    assert bundle["overall"] == round(sum(scored) / len(scored))

    from app.services.seo.seo_report_html import render_seo_monday_html
    html = render_seo_monday_html(bundle["executive_spec"])
    assert "NOT MEASURED" in html


# ── Roadmap: one horizon per issue ─────────────────────────────────────────────

def test_no_issue_appears_in_two_horizons():
    """The tiers topped up from `flat[:5]` when nothing qualified as quick, so the same
    item sat under "Do This Week" and again under "90+ Days"."""
    from app.services.seo.seo_report_builder import _build_roadmap

    issues = [
        {"title": "High effort thing", "effort": "High", "priority": "P2", "severity": "warning"},
        {"title": "Medium effort thing", "effort": "Medium", "priority": "P2", "severity": "warning"},
        {"title": "Low effort thing", "effort": "Low", "priority": "P3", "severity": "info"},
    ]
    road = _build_roadmap(issues)
    seen = [f["action"] for t in ("quick", "medium", "long") for f in road[t]]
    assert len(seen) == len(set(seen))
    assert [f["action"] for f in road["quick"]] == ["Low effort thing"]
    assert [f["action"] for f in road["long"]] == ["High effort thing"]


def test_quick_tier_is_empty_rather_than_padded_with_big_jobs():
    from app.services.seo.seo_report_builder import _build_roadmap

    road = _build_roadmap([
        {"title": "Sprint of work", "effort": "High", "priority": "P1", "severity": "critical"},
    ])
    assert road["quick"] == []
    assert [f["action"] for f in road["long"]] == ["Sprint of work"]


def test_low_effort_warning_can_be_a_quick_win():
    """Requiring P1 as well meant no warning could ever qualify, however small."""
    from app.services.seo.seo_report_builder import _build_roadmap

    road = _build_roadmap([
        {"title": "One-line sitemap fix", "effort": "Low", "priority": "P2", "severity": "warning"},
    ])
    assert [f["action"] for f in road["quick"]] == ["One-line sitemap fix"]


def test_coverage_notes_are_not_scheduled_as_work():
    from app.services.seo.seo_report_builder import _build_roadmap

    road = _build_roadmap([
        {"title": "Off-page authority not measured in this crawl", "effort": "Low",
         "priority": "P3", "severity": "info", "coverage_note": True},
        {"title": "Real fix", "effort": "Low", "priority": "P2", "severity": "warning"},
    ])
    assert [f["action"] for f in road["quick"]] == ["Real fix"]


def test_code_appendix_never_invents_a_filename():
    """A generic block preloading "/hero.webp" sat in the same appendix as the snippet
    naming the site's real hero, telling the reader to preload a file it does not serve."""
    from app.services.seo.seo_report_builder import _build_code_fixes

    fixes = _build_code_fixes(
        [{"title": "LCP slow", "category_id": "performance", "severity": "critical"}],
        "example.com", "Next.js")
    joined = " ".join(f["code"] for f in fixes)
    assert "/hero.webp" not in joined
    assert "/logo.svg" not in joined


# ── E-E-A-T remediation ────────────────────────────────────────────────────────

def _remediator(payload):
    """A specialist whose only live dependency - the model call - is replaced."""
    from app.agents.marketing.seo_specialist import SeoSpecialist

    class _Stub(SeoSpecialist):
        def __init__(self): pass
        def _llm_json_ctx(self, *a, **k): return payload
    return _Stub()


def test_eeat_fix_names_the_place_on_the_page_and_what_to_supply():
    """The score used to arrive beside "E-E-A-T gap: add specific figures cited" - the name
    of the check restated as an instruction, identical for every site."""
    out = _remediator({"fixes": [{
        "signal": "author credentials / bio",
        "where": 'below the "Client Success Stories" section',
        "change": "Add an author bio block with name, title and certifications",
        "you_must_supply": "The real name and credentials of the author",
    }]})._eeat_remediation(["author credentials / bio (Expertise)"], "page copy", {})

    assert 'below the "Client Success Stories" section' in out[0]
    assert "You need to supply: The real name" in out[0]
    assert "In below" not in out[0]          # `where` carries its own preposition
    assert "E-E-A-T gap" not in out[0]


def test_nothing_to_supply_adds_no_trailing_clause():
    out = _remediator({"fixes": [{
        "signal": "breadcrumb", "where": "under the top nav",
        "change": "Insert a breadcrumb trail", "you_must_supply": "",
    }]})._eeat_remediation(["breadcrumb (Authoritativeness)"], "copy", {})
    assert "You need to supply" not in out[0]


def test_gap_is_still_reported_when_the_model_fails():
    """A failed remediation call must not silently drop the finding."""
    from app.agents.marketing.seo_specialist import SeoSpecialist

    class _Boom(SeoSpecialist):
        def __init__(self): pass
        def _llm_json_ctx(self, *a, **k): raise RuntimeError("no llm")

    assert _Boom()._eeat_remediation(["specific figures cited (Experience)"], "copy", {}) == [
        "E-E-A-T gap: add specific figures cited (Experience)."]


def test_no_page_copy_means_no_model_call():
    """With nothing to read there is nothing page-specific to say, and guessing is worse."""
    called = []

    from app.agents.marketing.seo_specialist import SeoSpecialist

    class _Watch(SeoSpecialist):
        def __init__(self): pass
        def _llm_json_ctx(self, *a, **k):
            called.append(1)
            return {}

    assert _Watch()._eeat_remediation(["x (Trust)"], "", {}) == ["E-E-A-T gap: add x (Trust)."]
    assert not called


# ── Honest labels and scores ───────────────────────────────────────────────────

def test_internal_field_names_never_reach_the_reader():
    """"(has_visible_date = false)" and "(hero_preloaded = false, lazy = false)" were
    printed in findings. Withholding the signal is the real fix; this catches the rest."""
    from app.services.seo.seo_report_builder import _strip_leaked_fields as strip

    assert strip("No visible publication dates (has_visible_date = false)") == \
        "No visible publication dates"
    assert strip("Hero not preloaded (hero_preloaded = false, lazy = false)") == \
        "Hero not preloaded"
    # Prose that merely uses brackets or numbers must survive untouched.
    for keep in (
        "Sitemap lastmod dates are build timestamps (222 URLs share 2 value(s))",
        "Largest Contentful Paint (LCP) is 4.1s for real users (target ≤2.5s)",
        "Heavy client-side rendering (only 279 words server-rendered vs 1241 client-rendered)",
        "127 images served without explicit width/height",
    ):
        assert strip(keep) == keep


def test_off_page_is_unmeasured_rather_than_scored_from_outbound_links():
    """Off-page SEO is inbound authority. The crawl counts links pointing OUT, which say
    nothing about who links in - yet that produced a confident 52/100 for a category the
    report states two lines later it did not measure."""
    facts = _facts()
    facts["pages"][0]["external_links"] = 40
    bundle = build_seo_audit_bundle("https://example.com/", facts, None, [])
    cats = {c["id"]: c for c in bundle["executive_preview"]["categories"]}

    assert cats["offpage"]["score"] is None
    assert cats["offpage"]["status"] == "Not measured"
    # The observation itself is still shown.
    assert any("Outbound links" in p["title"] for p in cats["offpage"]["present"])
    # And an unmeasured category cannot move the headline grade.
    scored = [c["score"] for c in cats.values()
              if c["id"] != "overall" and c["score"] is not None]
    assert bundle["overall"] == round(sum(scored) / len(scored))


def test_competitor_section_is_named_for_what_it_measures():
    """It fetches no competitor; it scores this site against crawlable SEO hygiene."""
    bundle = build_seo_audit_bundle("https://example.com/", _facts(), None, [])
    names = {c["name"] for c in bundle["executive_preview"]["categories"]}
    assert "SEO Best-Practice Readiness" in names
    assert "vs. Competitors" not in names


def test_verified_line_quotes_the_source_the_findings_judge_on():
    """The section showed "CLS 0" as verified directly above "CLS is 0.19 for real users"."""
    psi = {"performance_score": 60, "lcp": "2.4 s", "cls": "0.0",
           "field_lcp_ms": 4068, "field_cls": 0.19}
    bundle = build_seo_audit_bundle("https://example.com/", _facts(), psi, [])
    perf = next(c for c in bundle["executive_preview"]["categories"] if c["id"] == "performance")
    detail = " ".join(p["detail"] for p in perf["present"])
    assert "0.19" in detail and "Real-user" in detail
    assert "lab LCP 2.4 s" in detail          # lab kept, but labelled as lab


# ── Units, and claims about competitors ────────────────────────────────────────

def test_metric_tone_reads_the_unit_instead_of_assuming_seconds():
    """PageSpeed reports the same metric either way - "0.3 s" here, "Root document took
    30 ms" there. Taking the bare number as seconds rated a 30ms server response POOR."""
    from app.services.seo.seo_report_html import _metric_tone

    assert _metric_tone("TTFB", "Root document took 30 ms")[0] == "GOOD"
    assert _metric_tone("TTFB", "0.3 s")[0] == "GOOD"
    assert _metric_tone("TTFB", "2.2 s")[0] == "POOR"
    assert _metric_tone("LCP", "1200 ms")[0] == "GOOD"
    assert _metric_tone("LCP", "4.5 s")[0] == "POOR"
    # Blocking metrics are judged in ms and must survive a value given in seconds.
    assert _metric_tone("TBT", "100 ms")[0] == "GOOD"
    assert _metric_tone("INP", "0.8 s")[0] == "POOR"
    # CLS is unitless and must not be rescaled by either branch.
    assert _metric_tone("CLS", "0.19")[0] == "NEEDS IMPROVEMENT"
    assert _metric_tone("CLS", "0.05")[0] == "GOOD"


def test_entity_gaps_are_dropped_when_no_competitor_was_fetched():
    """With nothing to compare against the model still filled `gap_entities`, and the
    report presented invented rivals' coverage as observed fact."""
    from app.agents.marketing.seo_specialist import SeoSpecialist

    class _Stub(SeoSpecialist):
        def __init__(self): pass
        def analyze_entities(self, url):
            return {"our_entities": [{"entity": "SEO", "type": "method", "salience": "primary"}],
                    "gap_entities": [], "compared": []}

    sec = _Stub()._entity_section("https://example.com")
    assert "No competitor was fetched" in sec["note"]
    assert not [r for r in sec["table"]["rows"] if "competitor covers it" in str(r)]


def test_entity_gaps_name_the_competitors_they_were_measured_against():
    from app.agents.marketing.seo_specialist import SeoSpecialist

    class _Stub(SeoSpecialist):
        def __init__(self): pass
        def analyze_entities(self, url):
            return {"our_entities": [{"entity": "SEO", "type": "method", "salience": "primary"}],
                    "gap_entities": [{"entity": "PPC", "type": "method", "seen_on": "rival.com"}],
                    "compared": ["rival.com"]}

    assert "rival.com" in _Stub()._entity_section("https://example.com")["note"]


def test_date_schema_snippet_carries_no_ready_to_paste_dates():
    """The block sits under a Copy button beside a finding that the page has no date, so
    the likeliest use is pasting it unchanged - which publishes a date that never was."""
    from app.services.seo.seo_report_builder import _schema_snippet_for

    snippet = _schema_snippet_for("No visible publication date", "example.com", {}) or ""
    assert "REPLACE-WITH-REAL-PUBLISH-DATE" in snippet
    assert '"datePublished": "2026-01-15"' not in snippet


# ── Client rendering, grammar evidence, score arithmetic ───────────────────────

def _csr_facts(server, client, h1):
    f = _facts()
    f["pages"] = f["pages"][:1]
    f["pages"][0].update({"server_rendered_word_count": server,
                          "client_rendered_word_count": client,
                          "word_count": server + client, "h1_count": h1})
    return f


def _csr_finding(server, client, h1):
    bundle = build_seo_audit_bundle("https://example.com/", _csr_facts(server, client, h1), None, [])
    return next((i for i in bundle["issues"]
                 if "client-render" in i["title"].lower() or "JavaScript" in i["title"]), None)


def test_client_rendering_alone_is_an_observation_not_a_warning():
    """Server shell then hydration is how every App Router site works. Warning on the split
    itself tells a modern site its own architecture is a fault."""
    f = _csr_finding(279, 1241, h1=1)          # the real shape of the tested site
    assert f["severity"] == "info"
    assert f["score_impact"] == 0


def test_client_rendering_warns_only_when_the_server_response_is_starved():
    """All three have to hold: almost no server copy, a large hydrated payload, no H1."""
    assert _csr_finding(80, 1500, h1=0)["severity"] == "warning"
    assert _csr_finding(80, 1500, h1=1)["severity"] == "info"    # H1 is there
    assert _csr_finding(80, 400, h1=0)["severity"] == "info"     # payload is small
    assert _csr_finding(500, 1500, h1=0)["severity"] == "info"   # server copy is fine


def test_grammar_samples_carry_the_text_and_the_suggestion():
    """"89 grammar issues" invites "show me" and a bare count cannot answer it."""
    from app.services.content import content_quality as cq

    text = "This are a test sentence with a error in it."

    class _Resp:
        status_code = 200
        @staticmethod
        def json():
            return {"matches": [{
                "offset": 5, "length": 3, "message": "Possible agreement error",
                "replacements": [{"value": "is"}, {"value": "were"}],
                "context": {"text": text}, "rule": {"category": {"name": "Grammar"}},
            }]}

    class _Client:
        @staticmethod
        def post(*a, **k): return _Resp()

    original = cq.get_client
    cq.get_client = lambda: _Client()
    try:
        out = cq.ContentQuality().grammar_check(text)
    finally:
        cq.get_client = original

    assert out["issues"] == 1
    sample = out["samples"][0]
    assert sample["found"] == "are"                  # the text objected to
    assert "agreement" in sample["message"]          # why
    assert sample["suggestion"].startswith("is")     # what to put instead
    assert sample["rule"] == "Grammar"


def test_score_breakdown_shows_every_step_to_the_final_number():
    """"User Experience 36/100" arrived with nothing behind it - no way to see what
    produced it or which fix would move it."""
    from app.services.seo.seo_report_builder import _score_breakdown

    steps = _score_breakdown(81, [
        {"title": "LCP is 4.1s for real users", "severity": "critical", "measured": True},
        {"title": "CLS is 0.19 for real users", "severity": "warning", "measured": True},
        {"title": "Reduce unused JavaScript", "severity": "warning", "measured": True},
        # Written by the model, not measured: there to be read, and takes nothing off.
        {"title": "Large JavaScript slows the first load", "severity": "critical",
         "verified": True},
    ])
    assert steps[0] == {"label": "Starting score", "delta": None, "running": 81}
    assert [s["delta"] for s in steps[1:-1]] == [-14, -7, -7]
    assert steps[-1]["running"] == 53
    # The arithmetic has to actually add up.
    assert steps[0]["running"] + sum(s["delta"] for s in steps[1:-1]) == steps[-1]["running"]


def test_breakdown_is_attached_to_each_measured_category():
    bundle = build_seo_audit_bundle("https://example.com/", _facts(), None, [])
    for cat in bundle["executive_preview"]["categories"]:
        if cat["id"] == "overall" or cat["score"] is None:
            continue
        steps = cat.get("breakdown") or []
        if steps:
            assert steps[-1]["running"] == cat["score"]


# ── a sub-100 score must explain itself in the section, not only in a toggle ────
# "Content SEO 82/100" printed directly above "No issues flagged in this section" reads as
# a contradiction. The deductions were already computed - they just sat inside the collapsed
# "How this score was calculated" block, where the reader who needs them never looks.

from app.services.seo.seo_report_html import _issue_cards

_CONTENT_82 = {
    "id": "content", "name": "Content SEO", "score": 82,
    "breakdown": [
        {"label": "Base", "delta": 100, "is_input": True},
        {"label": "No visible publish date on 14 pages", "delta": -12, "running": 88},
        {"label": "Author credentials missing", "delta": -6, "running": 82},
    ],
}


def test_section_without_issue_cards_names_what_cost_the_points():
    html = _issue_cards([], _CONTENT_82)
    assert "18 points off" in html
    assert "No visible publish date on 14 pages (-12)" in html
    assert "Author credentials missing (-6)" in html
    assert "No issues flagged" not in html


def test_a_full_score_still_reads_as_clean():
    html = _issue_cards([], {"score": 100, "breakdown": []})
    assert "No issues flagged in this section." in html


def test_sub_100_with_no_deductions_recorded_falls_back():
    """Nothing to name - say the plain thing rather than an empty sentence."""
    html = _issue_cards([], {"score": 74, "breakdown": [
        {"label": "Base", "delta": 100, "is_input": True}]})
    assert "No issues flagged in this section." in html


def test_real_issue_cards_win_over_the_summary_line():
    html = _issue_cards([{"title": "Thin content", "severity": "warning",
                          "summary": "s", "category": "Content"}], _CONTENT_82)
    assert "points off come from" not in html
    assert "Thin content" in html


def test_long_deduction_lists_are_summarised():
    cat = {"score": 40, "breakdown": [{"label": f"Issue {i}", "delta": -10, "running": 90 - i}
                                      for i in range(6)]}
    html = _issue_cards([], cat)
    assert "+2 more" in html
