"""Findings the audit was inventing about itself, its checker, or nothing at all."""

from app.services.seo.seo_audit_service import _text


def test_tag_stripping_does_not_become_the_sites_grammar_problem():
    """Every tag is replaced by a space, so a nav of twenty links left twenty spaces in a
    row. The grammar checker then reported 242 "you repeated a whitespace" findings and the
    founder was told their copy needed 364 corrections. We were grading our own stripping.
    """
    html = "<nav><a>One</a><a>Two</a><a>Three</a></nav><p>Real   copy here.</p>"
    out = _text(html)
    assert "  " not in out
    # Each link is its own block, so they stay separate lines rather than running together
    # into a sentence nobody wrote. Runs of spaces are still ours to remove.
    assert out == "One\nTwo\nThree\nReal copy here."


def test_a_block_that_only_opens_still_ends_the_line_above():
    """<span>Did</span><h4>Drafted a summary</h4> has no closing block tag between the badge
    and the heading, so breaking only on closes glued them into "Did Drafted a summary" - and
    the checker reported "after the auxiliary verb 'do', use the base form of a verb" about a
    sentence the page never contained."""
    out = _text("<div><span>Did</span><h4>Drafted a 1-page summary</h4></div>")
    assert out == "Did\nDrafted a 1-page summary"


def test_a_line_wrapped_mid_sentence_is_put_back_together():
    """A <br> inside a sentence is a layout break, not a sentence break. Split there,
    "It doesn't wait / to be asked." became two paragraphs and the second was reported for
    not starting with a capital letter."""
    assert _text("<p>It doesn't wait<br>to be asked.</p>") == "It doesn't wait to be asked."
    # A real new block that happens to follow an unpunctuated one is NOT joined.
    assert _text("<li>Services</li><h2>Services</h2>") == "Services\nServices"


def test_a_heading_stays_one_line():
    """Block boundaries are prose structure; inside a single heading they are just markup,
    and a stored title carrying a line break puts one through every export made from it."""
    from app.services.seo.seo_audit_service import _line

    assert _line("Your command<br>centre") == "Your command centre"


def test_robots_dollar_anchor_is_respected():
    """"Disallow: /marketplace$" blocks that one page. Read as a prefix it swallows
    /marketplace-agents, which the site does want indexed - and the audit reported a
    critical conflict that did not exist."""
    from app.services.seo.seo_report_builder import build_seo_audit_bundle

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
    """"Agentra" was flagged as a possible spelling error with "Avoid, Favor, Favorite"
    offered as fixes. A founder who opens a list of 364 issues and finds their company name
    at the top stops trusting the number."""
    from app.services.content.content_quality import ContentQuality

    text = "Agentra builds AI teams. Agentra is fast. We love Agentra and Agentra ships."
    brand = {"offset": text.index("Agentra"), "length": len("Agentra"),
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
    from app.services.seo.seo_report_builder import build_seo_audit_bundle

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
    from app.services.seo.seo_report_builder import build_seo_audit_bundle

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
    from app.services.seo.seo_report_builder import facts_for_model

    facts = {"pages": [{"url": "https://x.com/", "duplicate_alt_values": ["brand"],
                        "word_count": 400}]}
    assert "duplicate_alt_values" not in facts_for_model(facts)["pages"][0]
    assert "word_count" in facts_for_model(facts)["pages"][0]


def test_the_address_capture_starts_at_a_word():
    """It was reporting "licy Contact Info 1688 Sector 82..." - the tail of "Policy" from
    the footer link above the address."""
    from app.services.seo.seo_audit_service import SeoAuditService

    html = ("<a>Privacy Policy</a><p>Contact Info 1688 Sector 82, JLPL Industrial Area, "
            "Sahibzada Ajit Singh Nagar, Punjab 140308</p>")
    addr = SeoAuditService._detect_contact(html)["address_hint"]
    assert addr and not addr.lower().startswith("licy")
    assert addr.startswith("1688")


def test_an_emoji_does_not_shift_every_offset_after_it():
    """LanguageTool is Java and counts UTF-16 units; Python counts code points. One emoji in
    a heading and every offset after it arrives one too high, so samples come back sliced a
    character late - "uesday" for "Tuesday", "o " for "on " - and the proper-noun filter
    compares characters that are not the flagged word at all."""
    from app.services.content.content_quality import ContentQuality

    text = "Ship it 🚀 on Tuesday, July 8"
    word = "Tuesday"
    u16 = len(text[:text.index(word)].encode("utf-16-le")) // 2   # what the checker reports
    assert u16 != text.index(word)                                # the two genuinely disagree
    m = {"offset": u16, "length": len(word), "rule": {"issueType": "misspelling"}}
    fixed = ContentQuality._to_codepoint_offsets(text, [m])[0]
    assert text[fixed["offset"]:fixed["offset"] + fixed["length"]] == word

    # Text with no astral characters is passed through untouched.
    plain = "Ship it on Tuesday"
    assert ContentQuality._to_codepoint_offsets(plain, [m]) == [m]


def test_a_word_another_english_spells_that_way_is_not_a_mistake(monkeypatch):
    """The checker resolves to one variant and reports the other as wrong: under en-US a site
    is told "centre" is a spelling mistake, under en-GB the same page is told "organization"
    is. Neither is a mistake - it is us asserting a dialect the site never claimed. Answered
    by asking the other dictionary rather than by a table of -ise/-ize pairs, so it holds for
    words nobody thought to list."""
    from app.services.content import content_quality as cq_mod
    from app.services.content.content_quality import ContentQuality

    text = "Our centre is open. We recieve orders."
    spell = {"issueType": "misspelling", "id": "MORFOLOGIK_RULE_EN_US"}
    matches = [
        {"offset": text.index("centre"), "length": 6, "rule": spell},
        {"offset": text.index("recieve"), "length": 7, "rule": spell},
        {"offset": 0, "length": 3, "rule": {"issueType": "grammar", "id": "EN_A_VS_AN"}},
    ]

    asked = {}

    class _Res:
        status_code = 200

        @staticmethod
        def json():
            # The other dictionary knows "centre" and does not know "recieve".
            probe = asked["text"]
            return {"matches": [{"offset": probe.index("recieve"), "length": 7, "rule": spell}]}

    class _Client:
        @staticmethod
        def post(url, data=None, timeout=None):
            asked.update(data or {})
            return _Res()

    monkeypatch.setattr(cq_mod, "get_client", lambda: _Client())
    kept = ContentQuality._drop_other_variant_spellings(text, matches, "en-US")

    assert asked["language"] == "en-GB"          # asked the OTHER variant
    assert asked["enabledOnly"] == "true"        # its dictionary, not its preferences
    found = [text[m["offset"]:m["offset"] + m["length"]] for m in kept]
    assert "centre" not in found                 # spelt that way on purpose elsewhere
    assert "recieve" in found                    # in no variant's dictionary - still a typo
    assert len(kept) == 2                        # the grammar flag is untouched


def test_the_variant_probe_is_skipped_when_it_cannot_apply():
    """No spelling flags, or a page checked in another language, means there is nothing to
    ask and no second English to ask about."""
    from app.services.content.content_quality import ContentQuality

    grammar = [{"offset": 0, "length": 3, "rule": {"issueType": "grammar", "id": "X"}}]
    assert ContentQuality._drop_other_variant_spellings("abc", grammar, "en-US") == grammar
    spell = [{"offset": 0, "length": 3, "rule": {"issueType": "misspelling"}}]
    assert ContentQuality._drop_other_variant_spellings("abc", spell, "es") == spell


def test_a_sitemap_that_lists_relative_paths_is_still_crawlable():
    """The spec asks for absolute URLs and most sitemaps oblige - basecamp.com lists
    "/shapeup", "/handbook", "/guides/...". Handed to the fetcher as-is, all nineteen sampled
    pages failed, and the audit reported on the one page that had worked, the homepage, while
    the header said "Sitemap Size: 171 URLs"."""
    from app.services.seo.seo_audit_service import SeoAuditService
    from app.core.http_client import get_client

    xml = ("<urlset><url><loc>/shapeup</loc></url><url><loc>/handbook</loc></url>"
           "<url><loc>https://x.com/absolute</loc></url></urlset>")

    class _R:
        status_code, text = 200, xml

    class _C:
        @staticmethod
        def get(url, **kw):
            return _R()

    import app.services.seo.seo_audit_service as mod
    real = mod.get_client
    mod.get_client = lambda: _C()
    try:
        sm = SeoAuditService()._sitemap("https://x.com", [])
    finally:
        mod.get_client = real

    assert sm["url_count"] == 3
    assert all(u.startswith("https://x.com/") for u in sm["sample_urls"]), sm["sample_urls"]
    assert "https://x.com/absolute" in sm["sample_urls"]
    assert get_client  # the module's own client is restored


def test_core_web_vitals_are_judged_on_real_users_when_we_have_them():
    """A page whose Chrome UX Report says LCP 1.4s, INP 120ms and CLS 0.00 - all three GOOD,
    i.e. passing on the data Google ranks on - was headed "CWV STATUS: FAILED" because one
    throttled lab load measured 20.2s. Lab finds the cause; the field is the assessment."""
    import re

    from app.services.seo.seo_report_html import _cwv_block

    psi = {"lcp": "20.2 s", "cls": "0.035", "tbt": "0 ms",
           "field_lcp_ms": 1400, "field_inp_ms": 120, "field_cls": 0,
           "desktop": {"lcp": "3.1 s", "cls": "0.034"}}
    html = _cwv_block(psi)
    assert re.search(r"CWV STATUS: (\w+)", html).group(1) == "PASSING"
    assert "real-user (CrUX) data" in html
    assert "single throttled load" in html          # the lab number is still explained

    # Real users genuinely failing still fails.
    assert "FAILED" in _cwv_block(dict(psi, field_lcp_ms=5200))

    # With no field data the lab is all there is, and the note says so.
    lab_only = {k: v for k, v in psi.items() if not k.startswith("field_")}
    html2 = _cwv_block(lab_only)
    assert re.search(r"CWV STATUS: (\w+)", html2).group(1) == "FAILED"
    assert "no real-user data" in html2


def test_an_email_address_does_not_make_a_company_a_local_business():
    """Every business on the internet publishes one, including software sold in a hundred
    countries from no address at all - and one address in a footer pulled a global SaaS
    product into Local SEO, graded it 15/100 "Critical Gap", and offered local-pack advice."""
    from app.services.seo.seo_report_builder import build_seo_audit_bundle

    facts = {"pages_checked": 1, "robots": {"exists": True},
             "sitemap": {"reachable": True, "url_count": 1},
             "local_signals": {"has_email": True},
             "pages": [{"url": "https://x.com/", "status": 200, "title": "A Fine Title Here",
                        "title_length": 17, "meta_description": "d",
                        "meta_description_length": 1, "h1_count": 1, "h2_count": 2,
                        "word_count": 900, "jsonld_types": [], "canonical": "https://x.com/"}],
             "duplicate_titles": [], "duplicate_descriptions": []}
    cats = {c["id"]: c for c in
            build_seo_audit_bundle("https://x.com/", facts, None, [])["deep_dive_preview"]["categories"]}
    assert cats["local"]["score"] is None

    # A real place signal brings the section back.
    facts["local_signals"]["has_address_hint"] = True
    cats = {c["id"]: c for c in
            build_seo_audit_bundle("https://x.com/", facts, None, [])["deep_dive_preview"]["categories"]}
    assert isinstance(cats["local"]["score"], int)


def test_a_measured_row_owns_the_metrics_named_in_its_evidence():
    """The composite PageSpeed row is titled "Lighthouse performance score 64/100" and carries
    "LCP 20.2 s, CLS 0.035, TBT 0 ms" as its impact. Read by title alone it owned no vital, so
    the model's "Mobile Largest Contentful Paint is 20.2 seconds" survived beside it as a
    second, unmeasured finding about the same number."""
    from app.services.seo.seo_report_builder import _drop_metrics_owned_by

    owner = [{"issue": "Lighthouse performance score 64/100 (mobile)",
              "impact": "LCP 20.2 s, CLS 0.035, TBT 0 ms"}]
    kept = _drop_metrics_owned_by(owner, [
        {"issue": "Mobile Largest Contentful Paint (LCP) is 20.2 seconds"},
        {"issue": "Meta description length is 183 characters"},
    ])
    assert [c["issue"] for c in kept] == ["Meta description length is 183 characters"]


def test_a_duplicate_description_can_still_be_paired_to_its_pages():
    """_dupes truncated the value it reported at 90 characters while pages store the
    description as served, so the report could never match one to the other - and a meta
    description is typically 150-160. Every duplicate description came back as "found across
    sampled pages" with the site's own domain as the only location, and the two pages that
    actually clash were never named."""
    from app.services.seo.seo_audit_service import SeoAuditService
    from app.services.seo.seo_report_builder import build_seo_audit_bundle

    desc = ("Trusted by millions, Basecamp puts everything you need to get work done in one "
            "place. It is the calm, organized way to manage projects and communicate.")
    assert len(desc) > 90, "the case only exists past the old cut"
    dupes = SeoAuditService._dupes([desc, desc])
    assert dupes == [desc]

    page = lambda u: {"url": u, "status": 200, "title": "A Perfectly Fine Title Here Now",
                      "title_length": 31, "meta_description": desc,
                      "meta_description_length": len(desc), "h1_count": 1, "h2_count": 2,
                      "word_count": 900, "jsonld_types": [], "canonical": u,
                      "img_count": 0, "img_with_alt": 0, "has_breadcrumb": True}
    facts = {"pages_checked": 2,
             "pages": [page("https://x.com/a"), page("https://x.com/b")],
             "robots": {"exists": True}, "sitemap": {"reachable": True, "url_count": 2},
             "duplicate_titles": [], "duplicate_descriptions": dupes}

    found = next(i for i in build_seo_audit_bundle("https://x.com/", facts, None, [])["issues"]
                 if "Duplicate" in i["title"])
    assert "on 2 pages" in found["title"]
    assert set(found["affected_pages"]) == {"x.com/a", "x.com/b"}
    assert "x.com/a, x.com/b" in found["evidence"]
    # The value is still cut for display - that is about line length, not identity.
    assert len(found["evidence"]) < len(desc) + 60
