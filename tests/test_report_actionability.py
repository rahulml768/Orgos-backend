"""What a developer receiving this report needs before they can start.

Every finding here was true and still unusable: it named a fault and a count, and left the
reader to work out which pages it meant, how the count split between them, and whether the
page they were about to open had even been looked at.
"""

from app.services.seo_report_builder import build_seo_audit_bundle, _fact_issue
from app.services.seo_report_html import render_seo_monday_html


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

    assert "Measured:" in html
    assert "9 H5 + 4 H6" in html
    # And the reason it matters is still there - the evidence is added, not swapped in.
    assert "obscure the document" in html


def test_a_long_page_list_says_how_many_it_did_not_show():
    """Truncated silently at four, "Affected: a, b, c, d" reads as the complete list."""
    issue = _fact_issue(
        "Something", "On-Page", "warning", "Fix it.", "Because.", score_hit=4,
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
    assert "+8 more" in html                       # 4 shown on the card


def test_the_executive_summary_names_a_location_too():
    """It carried the title and the reason and nothing about location, so the first question
    it produced - "which page?" - could only be answered by opening the deep dive."""
    pages = [_page("https://x.com/", h5_count=9, h6_count=4),
             _page("https://x.com/a", h5_count=10, h6_count=1)]
    cats = {c["id"]: c for c in _bundle(pages)["executive_preview"]["categories"]}
    detail = " ".join(i["detail"] for i in cats["onpage"]["issues"])
    assert "Where: x.com" in detail
