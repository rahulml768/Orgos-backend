"""The report checking itself, so a broken one does not wait to be read.

Every bug fixed in the report builder was found the same way: someone opened a finished
report and noticed it contradicting itself. That does not scale - there is always another
site, and the next contradiction is on one nobody thought to open. These rules compare the
report with itself, on every run, and each one is a contradiction that actually shipped.

A checker nobody tests is a checker that quietly returns nothing, so every rule here is
proved to fire on the shape that broke, and to stay quiet on a clean report.
"""

from app.services.seo.seo_report_builder import build_seo_audit_bundle, self_check


def _page(url, **over):
    p = {"url": url, "status": 200, "title": "A Perfectly Reasonable Title Here",
         "title_length": 33, "meta_description": "d", "meta_description_length": 1,
         "h1_count": 1, "h2_count": 2, "word_count": 900, "jsonld_types": [],
         "canonical": url, "img_count": 0, "img_with_alt": 0,
         "images_without_dimensions": 0, "duplicate_alt_values": [],
         "h5_count": 0, "h6_count": 0, "has_breadcrumb": True}
    p.update(over)
    return p


def _bundle(pages, **facts_over):
    facts = {"pages_checked": len(pages), "pages": pages,
             "robots": {"exists": True},
             "sitemap": {"reachable": True, "url_count": 12},
             "duplicate_titles": [], "duplicate_descriptions": []}
    facts.update(facts_over)
    return build_seo_audit_bundle("https://x.com/", facts, None, [])


def test_a_real_report_passes_its_own_rules():
    """If the clean case tripped a rule, the check would be noise and get ignored."""
    pages = [_page("https://x.com/")] + [_page(f"https://x.com/p{n}") for n in range(4)]
    assert _bundle(pages)["self_check"] == []


def test_it_catches_a_count_with_no_addresses_behind_it():
    """"Breadcrumb navigation absent on 19 sampled inner pages" carried eight URLs."""
    b = _bundle([_page("https://x.com/")])
    issue = dict(b["issues"][0], title="Breadcrumbs absent on 9 sampled inner pages",
                 affected_pages=["x.com/"])
    assert any("counts 9 pages but names 1" in v
               for v in self_check(dict(b, issues=[issue])))


def test_it_catches_a_finding_about_a_page_nobody_opened():
    b = _bundle([_page("https://x.com/")])
    issue = dict(b["issues"][0], title="Something", affected_pages=["x.com/never-crawled"])
    assert any("not crawled" in v for v in self_check(dict(b, issues=[issue])))


def test_a_site_wide_disclosure_is_not_a_page_reference():
    """Where the entry URL redirects - notion.so to /en-us, gov.uk to www.gov.uk - the bare
    host is not among the crawled pages, and "off-page authority not measured" is about the
    property, not a page."""
    b = _bundle([_page("https://x.com/en-us")])
    issue = dict(b["issues"][0], title="Off-page authority not measured", affected_pages=["x.com"])
    assert not [v for v in self_check(dict(b, issues=[issue])) if "not crawled" in v]


def test_it_catches_an_unmeasured_finding_that_was_scheduled():
    """"Significant unused JavaScript (~300 ms)" headed Quick Wins under its own line saying
    the audit had not measured it."""
    b = _bundle([_page("https://x.com/")])
    guess = dict(b["issues"][0], title="Unused JavaScript", verified=False)
    prev = dict(b["deep_dive_preview"],
                roadmap={"quick": [{"action": "Unused JavaScript"}], "medium": [], "long": []})
    assert any("scheduled as work" in v
               for v in self_check(dict(b, issues=[guess], deep_dive_preview=prev)))


def test_it_catches_a_score_with_nothing_behind_it():
    """"Content SEO 82/100" beside "No issue detected in the sampled evidence"."""
    b = _bundle([_page("https://x.com/")])
    prev = dict(b["deep_dive_preview"],
                categories=[{"id": "content", "name": "Content SEO", "score": 82,
                             "breakdown": []}])
    assert any("nothing behind it" in v
               for v in self_check(dict(b, deep_dive_preview=prev)))


def test_it_catches_one_measurement_reported_twice():
    """The model's "Mobile Largest Contentful Paint is 20.2 seconds" beside the measured row."""
    b = _bundle([_page("https://x.com/")])
    base = b["issues"][0]
    two = [dict(base, title="Largest Contentful Paint (LCP) is 4.5s", affected_pages=["x.com/"]),
           dict(base, title="Mobile LCP is 20.2 seconds", affected_pages=["x.com/"])]
    assert any("LCP reported twice" in v for v in self_check(dict(b, issues=two)))


def test_it_catches_a_sample_that_did_not_resolve():
    """basecamp.com: a 171-URL sitemap of relative paths, every sampled page failing, and an
    audit of the one page that worked."""
    b = _bundle([_page("https://x.com/")], sitemap={"reachable": True, "url_count": 171})
    assert any("did not resolve" in v for v in self_check(b))


def test_a_finding_reports_the_points_the_score_actually_took():
    """Every rule declared score_hit beside its severity while the score subtracted
    _penalty(severity) - 14/7/3. All 23 disagreed with themselves: "robots.txt missing or
    inaccessible" told the reader it cost 8 points while the score dropped 14, and the
    breakdown showing the arithmetic was reading the other dial."""
    from app.services.seo.seo_report_builder import _fact_issue, _penalty

    for severity in ("critical", "warning", "info"):
        issue = _fact_issue("T", "Technical", severity, "Fix.", "Why.",
                            per_page={"x.com/": "seen"})
        assert issue["score_impact"] == _penalty(severity), severity

    # Every rule in a real report agrees with the score.
    pages = [_page("https://x.com/"), _page("https://x.com/a", word_count=100)]
    b = _bundle(pages)
    assert not [v for v in b["self_check"] if "points but the score moves" in v]
    for i in b["issues"]:
        expected = 0 if i.get("coverage_note") else _penalty(i.get("severity"))
        assert i["score_impact"] == expected, i["title"]


def test_a_coverage_note_costs_the_site_nothing():
    """"Content is mostly client-rendered" says in its own text that no action is needed,
    and "the LCP element is a paragraph" is a diagnostic telling you where to look. Both
    declared a zero cost and were charged three points anyway."""
    from app.services.seo.seo_report_builder import _fact_issue, _scoring

    note = _fact_issue("Observed something", "Technical", "info", "No action needed.",
                       "Not a fault.", pages=["x.com/"], coverage_note=True)
    assert note["score_impact"] == 0
    assert _scoring([note]) == []

    fault = _fact_issue("A real fault", "Technical", "info", "Fix it.", "It costs you.",
                        pages=["x.com/"])
    assert fault["score_impact"] == 3
    assert _scoring([fault]) == [fault]


def test_every_rule_is_a_declaration_in_one_place():
    """Each check used to be a stanza in a 500-line procedure with shared locals threaded
    between them, so adding one meant another branch and the drift was invisible. In a
    registry it can be counted."""
    from app.services.seo.seo_report_builder import FACT_RULES

    assert len(FACT_RULES) >= 20
    ids = [r.id for r in FACT_RULES]
    assert len(ids) == len(set(ids)), "rule ids must be unique"
    for r in FACT_RULES:
        assert callable(r.when) and callable(r.emit), r.id


def test_a_measured_finding_always_states_its_measurement():
    """7 of 23 rules fell back on "Confirmed from live crawl facts in this audit run" - a
    line that records a crawl happened and names nothing it found. Now that the rules are
    declarations, this is checkable rather than a habit each one kept or dropped."""
    from app.services.seo.seo_report_builder import _is_placeholder_evidence

    # A site that trips the rules which used to be silent: no sitemap, no schema, no
    # breadcrumbs, and an address with no LocalBusiness markup.
    pages = [_page("https://x.com/", jsonld_types=[])]
    b = _bundle(pages, sitemap={"reachable": False},
                local_signals={"has_phone": True, "has_address_hint": True},
                contact={"phone": "+1 555", "address_hint": "1 High St"})

    silent = [i["title"] for i in b["issues"]
              if i.get("measured") and not i.get("coverage_note")
              and _is_placeholder_evidence(i.get("evidence"))]
    assert not silent, silent
    assert not [v for v in b["self_check"] if "states no measurement" in v]


def test_a_coverage_note_may_measure_nothing():
    """Measuring nothing is precisely what it discloses, so the rule above must not fire on
    "off-page authority not measured in this crawl"."""
    b = _bundle([_page("https://x.com/")])
    note = next(i for i in b["issues"] if i.get("coverage_note"))
    assert not [v for v in self_check(dict(b, issues=[note]))
                if "states no measurement" in v]


def test_a_rule_withholds_the_signal_it_reports_on():
    """A signal the audit model can see is one it will write its own finding about, in its
    own words and often with its own number: shown img_count and img_with_alt it reported
    "6 out of 19 images lack alt text" beside the measured "13 images missing descriptive
    alt text", and shown title_length it reported "homepage title is only 8 characters long"
    beside "title length outside 30-65 characters on 1 page"."""
    from app.services.seo.seo_report_builder import (
        _AGENT_OWNED_PAGE_SIGNALS, FACT_RULES, facts_for_model)

    # Every signal a rule claims is withheld - derived, so a rule added tomorrow is covered
    # without anyone remembering a second list.
    for rule in FACT_RULES:
        for signal in rule.owns:
            assert signal in _AGENT_OWNED_PAGE_SIGNALS, f"{rule.id} owns {signal}"
    assert {"img_count", "img_with_alt", "title_length", "h1_count",
            "has_breadcrumb", "heading_order"} <= set(_AGENT_OWNED_PAGE_SIGNALS)

    page = {"url": "https://x.com/", "title": "A Title", "title_length": 8, "h1_count": 0,
            "h1_text": "Hi", "word_count": 900, "img_count": 19, "img_with_alt": 13,
            "og_title": "x", "has_breadcrumb": False, "jsonld_types": ["WebSite"],
            "meta_description": "d", "meta_description_length": 183}
    seen = facts_for_model({"pages": [page]})["pages"][0]

    for hidden in ("img_count", "img_with_alt", "title_length", "h1_count",
                   "og_title", "has_breadcrumb"):
        assert hidden not in seen, hidden
    # What the model still needs to reason about things no rule covers stays visible: the
    # title text for keyword work, the copy length, the schema types, and the description
    # length - which nothing deterministic reports on.
    for kept in ("title", "h1_text", "word_count", "jsonld_types",
                 "meta_description", "meta_description_length"):
        assert kept in seen, kept


def test_a_sitemap_index_is_followed_to_the_pages_it_points_at():
    """monday.com's robots.txt declares /sitemap_index.xml, whose six entries are other
    sitemaps. Read as pages, the audit crawled six XML files and reported "meta descriptions
    missing on 6 of 7 crawled pages", "thin content: 18 words" and an "article" with no
    publication date - scoring the site 33/100 for faults that belong to its sitemap format,
    under a header reading "7 of 6 URLs in the sitemap"."""
    b = _bundle([_page("https://x.com/sitemap.xml"), _page("https://x.com/a")],
                sitemap={"reachable": True, "url_count": 1})
    checks = " ".join(b["self_check"])
    assert "not a list of pages" in checks          # 2 pages crawled from a 1-URL sitemap
    assert "are not web pages" in checks            # and one of them is an XML file


def test_a_sitemap_may_list_documents_that_are_not_pages():
    """duckduckgo.com's sitemap includes its hiring PDFs. Graded as pages they have no
    title, no H1, no meta description and no schema, so they fail every on-page check by
    construction and pull the score down for it."""
    from app.services.seo.seo_audit_service import NOT_A_PAGE

    for ext in (".pdf", ".xml", ".json", ".jpg", ".docx"):
        assert ext in NOT_A_PAGE
    b = _bundle([_page("https://x.com/hiring/how_we_hire.pdf"), _page("https://x.com/")])
    assert any("are not web pages" in v for v in b["self_check"])


# -- the number is the site's, not the run's --------------------------------------------

def _model(issue, severity="critical", category="On-Page"):
    return {"category": category, "issue": issue, "severity": severity,
            "recommendation": "Fix it.", "impact": "It matters."}


def _short_titles():
    return ([_page("https://x.com/")]
            + [_page(f"https://x.com/p{n}", title="Short", title_length=5) for n in range(3)])


def _audit(pages, model_findings):
    facts = {"pages_checked": len(pages), "pages": pages, "robots": {"exists": True},
             "sitemap": {"reachable": True, "url_count": 12},
             "duplicate_titles": [], "duplicate_descriptions": []}
    return build_seo_audit_bundle("https://x.com/", facts, None, model_findings)


def test_one_crawl_scores_the_same_whatever_the_model_wrote_that_run():
    """One crawl of one site, audited three times, scored 69, 72 and 71. Each difference
    was a finding the model wrote that run - about titles, about alt text - charged on top
    of the rule that had already charged for the same fault."""
    pages = _short_titles()
    alone = _audit(pages, [])
    runs = [
        _audit(pages, [_model("Title tags are missing or duplicated on several pages")]),
        _audit(pages, [_model("Homepage lacks a unique, descriptive title tag", "warning"),
                       _model("Missing alt attributes for images", "warning")]),
        _audit(pages, [_model("No structured data (JSON-LD) for Organization", "info",
                              "Schema")]),
    ]
    for run in runs:
        assert run["overall"] == alone["overall"]
        assert run["scores"] == alone["scores"]


def test_what_the_model_wrote_is_still_there_to_read_and_says_it_cost_nothing():
    b = _audit(_short_titles(),
               [_model("Title tags are missing or duplicated on several pages")])
    written = [i for i in b["issues"] if not i.get("measured")]
    assert [i["title"] for i in written] == [
        "Title tags are missing or duplicated on several pages"]
    assert written[0]["score_impact"] == 0
    assert not any("points but the score moves" in v for v in b["self_check"])


def test_a_measured_fault_keeps_its_own_wording_when_the_model_names_it_too():
    """The model's version used to stand and the measured one was dropped - so the same
    fault was worded differently on every run and could not be compared between audits."""
    pages = _short_titles()
    measured = next(i["title"] for i in _audit(pages, [])["issues"]
                    if i.get("measured") and "title" in i["title"].lower())
    b = _audit(pages, [_model(measured, "info")])
    same = [i for i in b["issues"] if i["title"] == measured]
    assert len(same) == 1 and same[0]["measured"] and same[0]["severity"] != "info"


def test_a_page_named_with_its_scheme_is_still_a_page_that_was_crawled():
    """A model finding located from the crawl names "https://x.com/p0" where the page list
    says "x.com/p0". Read as two pages, every such audit declared itself inconsistent and
    the founder was told its findings might be wrong."""
    b = _audit(_short_titles(),
               [_model("Title tags are missing or duplicated on several pages")])
    located = next(i for i in b["issues"] if not i.get("measured"))
    assert any(str(p).startswith("https://") for p in located["affected_pages"])
    assert not any("not crawled" in v for v in b["self_check"])
