"""The heading outline, not just how many of each there are."""

from app.services.seo.seo_report_builder import build_seo_audit_bundle


def _facts(order):
    return {
        "pages_checked": 1, "robots": {"exists": True},
        "sitemap": {"reachable": True, "url_count": 1},
        "pages": [{"url": "https://x.com/", "status": 200, "title": "A Title Of Fine Length Here",
                   "title_length": 41, "meta_description": "d", "meta_description_length": 1,
                   "h1_count": 1, "h2_count": 1, "word_count": 500, "jsonld_types": [],
                   "canonical": "https://x.com/", "heading_order": order}],
        "duplicate_titles": [], "duplicate_descriptions": [],
    }


def _heading_issue(order):
    issues = build_seo_audit_bundle("https://x.com/", _facts(order), None, [])["issues"]
    return next((i for i in issues if "heading levels skipped" in i["title"].lower()), None)


def test_a_skipped_level_is_caught():
    """H2 followed by H4 says the H4 belongs to a section that was never opened. Counts
    cannot show it - a page that skips has the same six counts as one that does not - and
    H3 and H4 were not examined at all."""
    issue = _heading_issue([1, 2, 4])
    assert issue is not None
    assert "H2→H4" in issue["evidence"]


def test_a_correct_outline_raises_nothing():
    assert _heading_issue([1, 2, 3, 2, 3, 3]) is None


def test_going_back_up_is_not_a_skip():
    """H3 followed by H2 closes a subsection and opens the next - normal, and every page
    with more than one section does it."""
    assert _heading_issue([1, 2, 3, 2, 3]) is None


def test_the_count_is_singular_for_one_page():
    """"on 1 pages" is the kind of detail that makes a founder distrust the rest."""
    assert "on 1 page" in _heading_issue([1, 3])["title"]
    assert "on 1 pages" not in _heading_issue([1, 3])["title"]


def test_no_headings_recorded_means_no_claim():
    assert _heading_issue([]) is None
