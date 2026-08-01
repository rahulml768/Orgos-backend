"""Findings the audit was inventing about itself, its checker, or nothing at all."""

from app.services.seo_audit_service import _text


def test_tag_stripping_does_not_become_the_sites_grammar_problem():
    """Every tag is replaced by a space, so a nav of twenty links left twenty spaces in a
    row. The grammar checker then reported 242 "you repeated a whitespace" findings and the
    founder was told their copy needed 364 corrections. We were grading our own stripping.
    """
    html = "<nav><a>One</a><a>Two</a><a>Three</a></nav><p>Real   copy here.</p>"
    out = _text(html)
    assert "  " not in out
    assert out == "One Two Three Real copy here."


def test_robots_dollar_anchor_is_respected():
    """"Disallow: /marketplace$" blocks that one page. Read as a prefix it swallows
    /marketplace-agents, which the site does want indexed - and the audit reported a
    critical conflict that did not exist."""
    from app.services.seo_report_builder import build_seo_audit_bundle

    facts = {
        "pages_checked": 1,
        "robots": {"exists": True, "disallow_paths": ["/marketplace$", "/dashboard"]},
        "sitemap": {"reachable": True, "url_count": 2,
                    "sample_urls": ["https://x.com/marketplace-agents", "https://x.com/product"]},
        "pages": [{"url": "https://x.com/", "status": 200, "title": "X", "title_length": 1,
                   "meta_description": "d", "meta_description_length": 1, "h1_count": 1,
                   "h2_count": 1, "word_count": 400, "jsonld_types": [],
                   "canonical": "https://x.com/"}],
        "duplicate_titles": [], "duplicate_descriptions": [],
    }
    titles = [i["title"].lower() for i in
              build_seo_audit_bundle("https://x.com/", facts, None, [])["issues"]]
    assert not [t for t in titles if "robots.txt blocks" in t]

    # A genuine conflict is still caught.
    facts["robots"]["disallow_paths"] = ["/product"]
    titles = [i["title"].lower() for i in
              build_seo_audit_bundle("https://x.com/", facts, None, [])["issues"]]
    assert [t for t in titles if "robots.txt blocks" in t]


def test_a_word_the_page_uses_constantly_is_not_a_spelling_mistake():
    """"Zavorik" was flagged as a possible spelling error with "Avoid, Favor, Favorite"
    offered as fixes. A founder who opens a list of 364 issues and finds their company name
    at the top stops trusting the number."""
    from app.services.content_quality import ContentQuality

    text = "Zavorik builds AI teams. Zavorik is fast. We love Zavorik and Zavorik ships."
    brand = {"offset": text.index("Zavorik"), "length": len("Zavorik"),
             "rule": {"issueType": "misspelling", "id": "MORFOLOGIK_RULE_EN_US"}}
    assert ContentQuality._is_own_vocabulary(brand, text)

    # A word used once is still a typo, and grammar rules are never silenced by repetition.
    once = dict(brand, offset=text.index("builds"), length=len("builds"))
    assert not ContentQuality._is_own_vocabulary(once, text)
    grammar = dict(brand, rule={"issueType": "grammar", "id": "EN_A_VS_AN"})
    assert not ContentQuality._is_own_vocabulary(grammar, text)


def test_a_duplicate_needs_two_pages_before_it_claims_a_count():
    """"Duplicate title tags on 1 pages" is both ungrammatical and impossible: it meant the
    value was known but the matching page had not been paired to it."""
    from app.services.seo_report_builder import build_seo_audit_bundle

    def _facts(pages):
        return {"pages_checked": len(pages), "robots": {"exists": True},
                "sitemap": {"reachable": True, "url_count": 1},
                "pages": pages, "duplicate_titles": ["Same Title"],
                "duplicate_descriptions": []}

    page = lambda u, t: {"url": u, "status": 200, "title": t, "title_length": len(t),
                         "meta_description": "d", "meta_description_length": 1,
                         "h1_count": 1, "h2_count": 1, "word_count": 400,
                         "jsonld_types": [], "canonical": u}

    one = build_seo_audit_bundle("https://x.com/", _facts([page("https://x.com/a", "Same Title")]),
                                 None, [])["issues"]
    dup_one = next(i for i in one if "duplicate title" in i["title"].lower())
    assert "found across sampled pages" in dup_one["title"]
    assert "on 1 pages" not in dup_one["title"]

    two = build_seo_audit_bundle("https://x.com/", _facts([page("https://x.com/a", "Same Title"),
                                                           page("https://x.com/b", "Same Title")]),
                                 None, [])["issues"]
    dup = next(i for i in two if "duplicate title" in i["title"].lower())
    assert "on 2 pages" in dup["title"]
    assert "/a" in " ".join(dup["affected_pages"]) and "/b" in " ".join(dup["affected_pages"])


def test_partial_field_data_is_not_reported_as_none():
    """CrUX reports each vital separately and needs enough samples for each, so a URL can
    have real-user CLS and no real-user LCP. Testing only for field LCP printed "no field
    data for this URL yet" directly beneath a card headed "Real-World CrUX" showing CLS."""
    from app.services.seo_report_builder import build_seo_audit_bundle

    facts = {"pages_checked": 1, "robots": {"exists": True},
             "sitemap": {"reachable": True, "url_count": 1},
             "pages": [{"url": "https://x.com/", "status": 200, "title": "A Fine Title Here",
                        "title_length": 17, "meta_description": "d",
                        "meta_description_length": 1, "h1_count": 1, "h2_count": 2,
                        "word_count": 500, "jsonld_types": [], "canonical": "https://x.com/"}],
             "duplicate_titles": [], "duplicate_descriptions": []}
    psi = {"performance_score": 82, "lcp": "2.6 s", "cls": "0.246",
           "field_lcp_ms": None, "field_cls": 0.22}

    cats = {c["id"]: c for c in
            build_seo_audit_bundle("https://x.com/", facts, psi, [])["executive_preview"]["categories"]}
    detail = " ".join(p["detail"] for p in cats["performance"]["present"])
    assert "0.22" in detail
    assert "no field data for this URL yet" not in detail
    assert "no real-user LCP" in detail


def test_the_alt_signal_is_not_handed_to_the_model_as_well():
    """Reported twice at two severities otherwise - once measured, once model-written -
    and the reader has to work out they are the same fault."""
    from app.services.seo_report_builder import facts_for_model

    facts = {"pages": [{"url": "https://x.com/", "duplicate_alt_values": ["brand"],
                        "word_count": 400}]}
    assert "duplicate_alt_values" not in facts_for_model(facts)["pages"][0]
    assert "word_count" in facts_for_model(facts)["pages"][0]


def test_the_address_capture_starts_at_a_word():
    """It was reporting "licy Contact Info 1688 Sector 82..." - the tail of "Policy" from
    the footer link above the address."""
    from app.services.seo_audit_service import SeoAuditService

    html = ("<a>Privacy Policy</a><p>Contact Info 1688 Sector 82, JLPL Industrial Area, "
            "Sahibzada Ajit Singh Nagar, Punjab 140308</p>")
    addr = SeoAuditService._detect_contact(html)["address_hint"]
    assert addr and not addr.lower().startswith("licy")
    assert addr.startswith("1688")
