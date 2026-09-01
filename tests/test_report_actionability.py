"""What a developer receiving this report needs before they can start.

Every finding here was true and still unusable: it named a fault and a count, and left the
reader to work out which pages it meant, how the count split between them, and whether the
page they were about to open had even been looked at.
"""

import re

from app.services.seo.seo_report_builder import build_seo_audit_bundle, _fact_issue
from app.services.seo.seo_report_html import render_seo_monday_html


def _page(url, **over):
    p = {
        "url": url, "status": 200, "title": "A Perfectly Reasonable Title Here",
        "title_length": 33, "meta_description": "d", "meta_description_length": 1,
        "h1_count": 1, "h1_text": "Heading", "h2_count": 2, "word_count": 600,
        "jsonld_types": [], "canonical": url, "img_count": 0, "img_with_alt": 0,
        "images_without_dimensions": 0, "duplicate_alt_values": [],
        "h5_count": 0, "h6_count": 0, "has_breadcrumb": True,
    }
    p.update(over)
    return p


def _facts(pages, **over):
    f = {
        "pages_checked": len(pages), "pages": pages,
        "robots": {"exists": True}, "sitemap": {"reachable": True, "url_count": 222},
        "duplicate_titles": [], "duplicate_descriptions": [],
    }
    f.update(over)
    return f


def _bundle(pages, **over):
    return build_seo_audit_bundle("https://x.com/", _facts(pages, **over), None, [])


def test_the_report_says_which_pages_it_actually_opened():
    """"Pages Crawled: 8" against a 222-URL sitemap says the audit was a sample and not which
    sample. Every finding underneath is a statement about those pages and no others, so
    without the list "breadcrumbs absent on 7 inner pages" cannot be told apart from "absent
    site-wide", and a developer cannot check whether the page they were about to fix was
    examined at all."""
    urls = ["https://x.com/", "https://x.com/a", "https://x.com/b"]
    b = _bundle([_page(u) for u in urls])

    for preview in (b["executive_preview"], b["deep_dive_preview"]):
        meta = preview["meta"]
        assert meta["crawled_pages"] == ["x.com/", "x.com/a", "x.com/b"]
        assert "3 of 222 URLs in the sitemap" in meta["crawl_coverage"]

    for variant, preview in (("seo_deep_dive", b["deep_dive_preview"]),
                             ("seo_executive", b["executive_preview"])):
        html = render_seo_monday_html({"report_variant": variant, "preview": preview})
        assert "Pages examined in this audit" in html
        for short in meta["crawled_pages"]:
            assert short in html
        assert "3 of 222 URLs in the sitemap" in html


def test_a_count_across_pages_says_how_it_splits():
    """"61 images served without explicit width/height" listed six URLs and left the split
    between them unknown, so a developer could not tell whether one template was responsible
    or every page carried a few - and had to re-crawl to find out."""
    pages = [
        _page("https://x.com/", img_count=10, img_with_alt=2, images_without_dimensions=22),
        _page("https://x.com/a", img_count=4, img_with_alt=4, images_without_dimensions=3),
    ]
    issues = _bundle(pages)["issues"]

    unsized = next(i for i in issues if "width/height" in i["title"])
    assert "x.com/ - 22 image(s)" in unsized["evidence"]
    assert "x.com/a - 3 image(s)" in unsized["evidence"]

    alt = next(i for i in issues if "missing descriptive alt text" in i["title"])
    assert "x.com/ - 8 of 10 images" in alt["evidence"]


def test_a_finding_lists_only_the_pages_it_applies_to():
    """The generic-alt finding listed every crawled page whether or not it carried one of the
    values, sending a developer to open files that were never affected and making two bad
    templates look like a site-wide fault."""
    pages = [
        _page("https://x.com/", duplicate_alt_values=["x", "_"]),
        _page("https://x.com/clean"),
        _page("https://x.com/b", duplicate_alt_values=["_"]),
    ]
    alt = next(i for i in _bundle(pages)["issues"]
               if "Generic image alt text" in i["title"])
    assert set(alt["affected_pages"]) == {"x.com/", "x.com/b"}
    assert "x.com/clean" not in alt["affected_pages"]


def test_the_measured_detail_reaches_the_page_a_developer_opens():
    """The issue card printed why_matters and fell back to the evidence only when there was
    no why_matters - so on every finding that had both, the measured detail never rendered.
    All that survived was the general reason the issue matters, which is the one part they do
    not need in order to fix it."""
    pages = [_page("https://x.com/", h5_count=9, h6_count=4),
             _page("https://x.com/a", h5_count=10, h6_count=1)]
    preview = _bundle(pages)["deep_dive_preview"]
    html = render_seo_monday_html({"report_variant": "seo_deep_dive", "preview": preview})

    assert "Measured" in html
    assert "9 H5 + 4 H6" in html
    # And the reason it matters is still there - the evidence is added, not swapped in.
    assert "obscure the document" in html


def test_a_long_page_list_says_how_many_it_did_not_show():
    """Truncated silently at four, "Affected: a, b, c, d" reads as the complete list."""
    issue = _fact_issue(
        "Something", "On-Page", "warning", "Fix it.", "Because.",
        per_page={f"x.com/{n}": f"{n} thing(s)" for n in range(12)},
    )
    assert len(issue["affected_pages"]) == 12
    assert "+4 more" in issue["evidence"]          # 8 shown in the evidence breakdown

    html = render_seo_monday_html({
        "report_variant": "seo_deep_dive",
        "preview": {"categories": [{"id": "onpage", "name": "On-Page", "index": 1,
                                    "score": 50}],
                    "issues": [issue], "meta": {}, "counts": {}},
    })
    # The card hides nothing: it says how many pages are affected, and lists all of them
    # behind the disclosure.
    assert "12 page(s) affected" in html
    assert "Affected URLs (12)" in html
    for n in range(12):
        assert f"x.com/{n}" in html


def test_the_executive_summary_names_a_location_too():
    """It carried the title and the reason and nothing about location, so the first question
    it produced - "which page?" - could only be answered by opening the deep dive."""
    pages = [_page("https://x.com/", h5_count=9, h6_count=4),
             _page("https://x.com/a", h5_count=10, h6_count=1)]
    cats = {c["id"]: c for c in _bundle(pages)["executive_preview"]["categories"]}
    detail = " ".join(i["detail"] for i in cats["onpage"]["issues"])
    assert "Where: x.com" in detail


def test_a_counted_finding_can_name_every_page_it_counted():
    """"Breadcrumb navigation absent on 19 sampled inner pages" carried eight URLs and
    "Heading levels skipped on 13 pages" carried four. The reader was given a number and
    then denied the addresses behind most of it."""
    pages = [_page("https://x.com/")] + [
        _page(f"https://x.com/p{n}", has_breadcrumb=False) for n in range(11)
    ]
    bc = next(i for i in _bundle(pages)["issues"] if "Breadcrumb" in i["title"])
    assert "on 11 sampled inner pages" in bc["title"]
    assert len(bc["affected_pages"]) == 11


def test_the_starting_score_says_what_it_was_read_off():
    """"Content SEO 82/100" sat beside "No issue detected in the sampled evidence" - a clean
    bill of health and eighteen missing points with nothing anywhere to attribute them to.
    The band caps at 82 on purpose, because average word count is not content quality, and
    that has to be visible."""
    pages = [_page("https://x.com/", word_count=1500), _page("https://x.com/a", word_count=1400)]
    preview = _bundle(pages)["deep_dive_preview"]
    content = next(c for c in preview["categories"] if c["id"] == "content")

    assert content["score"] == 82 and not content["issues"]
    inputs = [s for s in content["breakdown"] if s.get("is_input")]
    assert inputs, "a score with no findings still has to explain itself"
    assert any("caps at 82" in (s.get("detail") or "") for s in inputs)

    html = render_seo_monday_html({"report_variant": "seo_deep_dive", "preview": preview})
    assert "How this score was calculated" in html
    assert "Average words per crawled page" in html


def test_an_unlocated_observation_is_not_labelled_measured():
    """"Observed during live crawl of X (20 pages)" records that a crawl ran, not that
    anything was seen. Printed under "Measured:", it turned a model's guess about resources
    that "might reside" under a disallowed path into a finding with evidence behind it."""
    from app.services.seo.seo_report_builder import _is_placeholder_evidence

    assert _is_placeholder_evidence("Observed during live crawl of x.com (20 pages).")
    assert _is_placeholder_evidence("Confirmed from live crawl facts in this audit run.")
    assert _is_placeholder_evidence("")
    assert not _is_placeholder_evidence("Per page: x.com - 22 image(s)")

    # verified=False is what the builder sets when no crawl signal could be matched to a
    # model finding - and it is that flag, not the wording of the evidence, that the label
    # now reads.
    issue = {"title": "Something might be wrong", "severity": "info",
             "why_matters": "It could matter.", "category": "Technical",
             "category_id": "technical", "verified": False,
             "evidence": "Observed during live crawl of x.com (20 pages).",
             "affected_pages": ["x.com"], "fix_steps": ["Check it."]}
    html = render_seo_monday_html({
        "report_variant": "seo_deep_dive",
        "preview": {"categories": [{"id": "technical", "name": "Technical", "index": 1,
                                    "score": 90}],
                    "issues": [issue], "meta": {}, "counts": {}},
    })
    assert "Measured:" not in html
    assert "Not measured" in html


def test_effort_counts_changes_not_pages():
    """Twenty pages carrying the same three alt values are one template and three edits.
    Sized by pages, that rated High and the roadmap filed a find-and-replace under
    "90+ days", below work that genuinely takes weeks."""
    same = _fact_issue(
        "Generic alt text", "On-Page", "warning", "Rewrite them.", "Because.",
        per_page={f"x.com/{n}": '"brand name"' for n in range(20)},
    )
    assert same["effort"] == "Medium"

    different = _fact_issue(
        "Thin content", "Content", "warning", "Expand them.", "Because.",
        per_page={f"x.com/{n}": f"{100 + n} words" for n in range(20)},
    )
    assert different["effort"] == "High"


def test_one_card_serves_the_founder_and_the_engineer_separately():
    """Both were handed the same block of text. A founder deciding whether this matters had
    to read past twenty URLs, a per-page measurement and a JSON-LD snippet to reach the one
    sentence they needed; an engineer had to read the business rationale again on every card
    to reach the addresses."""
    pages = [_page(f"https://x.com/p{n}", duplicate_alt_values=["brand"]) for n in range(9)]
    preview = _bundle(pages)["deep_dive_preview"]
    html = render_seo_monday_html({"report_variant": "seo_deep_dive", "preview": preview})

    card = re.search(r'<article class="icard".*?</article>', html, re.S).group(0)
    summary, sep, detail = card.partition('<details class="devbox">')
    assert sep, "the working detail has to sit behind a disclosure"

    # Open by default: the verdict, why it matters, and how much of the site it touches.
    assert "Show technical details" in detail
    assert "page(s) affected" in summary
    # Behind the toggle: every URL - not a truncated sample - plus what was measured.
    assert "Affected URLs" in detail
    assert "Measured" in detail
    assert summary.count("https://x.com/p") == 0
    for n in range(9):
        assert f"x.com/p{n}" in detail


def test_the_summary_does_not_say_the_same_thing_twice():
    """Impact repeated why_matters verbatim on most findings, so the part a founder reads
    was twice as long and said one thing."""
    issue = {"title": "Something", "severity": "warning", "category_id": "onpage",
             "category": "On-Page", "why_matters": "It costs you clicks.",
             "impact": "It costs you clicks.", "evidence": "Per page: x.com - 3",
             "affected_pages": ["x.com"], "fix_steps": ["Fix it."]}
    html = render_seo_monday_html({
        "report_variant": "seo_deep_dive",
        "preview": {"categories": [{"id": "onpage", "name": "On-Page", "index": 1, "score": 70}],
                    "issues": [issue], "meta": {}, "counts": {}},
    })
    assert html.count("It costs you clicks.") == 1

    # A genuinely different impact line is still shown.
    html2 = render_seo_monday_html({
        "report_variant": "seo_deep_dive",
        "preview": {"categories": [{"id": "onpage", "name": "On-Page", "index": 1, "score": 70}],
                    "issues": [dict(issue, impact="Roughly 4% of sessions.")], "meta": {},
                    "counts": {}},
    })
    assert "Roughly 4% of sessions." in html2


def test_the_developer_half_survives_leaving_the_browser():
    """A closed disclosure is not copied and does not print, so pasting the report into a
    ticket or saving it as a PDF dropped exactly the half it was written for. Paper has no
    toggle, and a developer reading a printout needs the URLs and the fix."""
    pages = [_page("https://x.com/", duplicate_alt_values=["brand"]),
             _page("https://x.com/a", duplicate_alt_values=["brand"])]
    html = render_seo_monday_html({"report_variant": "seo_deep_dive",
                                   "preview": _bundle(pages)["deep_dive_preview"]})

    # One control opens every finding at once, for reading or for printing.
    assert 'data-expand' in html
    assert "Expand all technical details" in html
    # And print does not depend on anyone having pressed it.
    assert "@media print" in html
    printed = html.split("@media print", 1)[1][:400]
    assert ".devbox>.devbody{display:block!important}" in printed.replace(" ", "").replace("\n", "")


def test_an_unmeasured_observation_cannot_score_or_schedule_itself():
    """"Significant unused JavaScript (~300 ms)" arrived rated CRITICAL, headed Quick Wins,
    counted as one of "2 critical" in the header, and took 14 points off User Experience -
    directly above its own line saying the audit had not measured it and the reader should
    confirm it before booking work. A score is arithmetic over things that were observed."""
    llm = [{"category": "UX", "issue": "Significant unused JavaScript (~300 ms).",
            "severity": "critical", "recommendation": "Defer unused JS.",
            "impact": "Lower total blocking time."}]
    pages = [_page("https://x.com/")]
    b = build_seo_audit_bundle("https://x.com/", _facts(pages), None, llm)

    guess = next(i for i in b["issues"] if "unused JavaScript" in i["title"])
    assert guess["verified"] is False
    # Still on the page - it is an observation worth checking, not a fabrication to delete.
    prev = b["deep_dive_preview"]
    assert any("unused JavaScript" in i["title"] for i in prev["issues"])
    # But out of the tally, out of the plan, and off the score.
    graded = [i for i in prev["issues"] if i.get("verified", True)]
    assert prev["counts"]["critical"] == sum(
        1 for i in graded if i.get("severity") == "critical")
    assert not [i for i in graded if "unused JavaScript" in i["title"]]
    assert prev["counts"]["unverified"] == 1
    for tier in ("quick", "medium", "long"):
        titles = " ".join(r["action"] for r in (prev.get("roadmap") or {}).get(tier, []))
        assert "unused JavaScript" not in titles
    # And no category's arithmetic ever names it.
    for c in prev["categories"]:
        labels = " ".join(str(s.get("label")) for s in (c.get("breakdown") or []))
        assert "unused JavaScript" not in labels

    # A measured finding is unaffected by any of this.
    measured = next(i for i in b["issues"] if i.get("measured"))
    assert measured["verified"] is True


def test_the_composite_pagespeed_score_is_not_a_third_penalty():
    """It was emitted first and unconditionally, with an impact line reading "LCP 4.5 s,
    CLS 0, TBT 40 ms" - a restatement of the findings underneath it. One slow paint then
    cost the category three penalties: the composite, the LCP finding, and the note naming
    which element owns the LCP. The number already appears in the Core Web Vitals card and
    as the category's starting score."""
    from app.services.seo.seo_report_builder import _psi_issue_rows

    with_vitals = _psi_issue_rows({"performance_score": 75, "lcp": "4.5 s", "cls": "0.3",
                                   "tbt": "40 ms", "field_cls": 30})
    titles = [r["issue"] for r in with_vitals]
    assert any("Cumulative Layout Shift" in t for t in titles)
    assert not [t for t in titles if "Lighthouse performance score" in t]

    # When nothing else fired, the composite is the only signal there is - keep it.
    alone = _psi_issue_rows({"performance_score": 75, "lcp": "1.2 s", "cls": "0.01",
                             "tbt": "30 ms"})
    assert [r["issue"] for r in alone if "Lighthouse performance score" in r["issue"]]


def test_our_own_coverage_note_is_not_blamed_on_the_model():
    """Reading the evidence and inferring from it put "Not measured - raised by the audit
    model from the page content" on "Off-page authority not measured in this crawl" - a
    deterministic note we write ourselves, about the audit's own reach. The finding already
    carries the answer."""
    note = _fact_issue("Off-page authority not measured in this crawl", "Off-Page", "info",
                       "Connect a backlink tool.", "Link equity was not queried.",
                       pages=["x.com/"], coverage_note=True)
    assert note["verified"] is True and note["coverage_note"] is True

    render = lambda issue: render_seo_monday_html({
        "report_variant": "seo_deep_dive",
        "preview": {"categories": [{"id": "offpage", "name": "Off-Page", "index": 1,
                                    "score": 50}],
                    "issues": [dict(issue, category_id="offpage")], "meta": {}, "counts": {}},
    })
    assert "raised by the audit model" not in render(note)

    # A model finding nothing could be matched to still says so.
    guess = dict(note, verified=False, coverage_note=False, title="Something might be wrong")
    assert "raised by the audit model" in render(guess)
