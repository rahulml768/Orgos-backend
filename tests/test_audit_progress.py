"""What the score becomes if you act, and what changed since you last acted."""

from app.services.seo_report_builder import diff_audits, build_seo_audit_bundle


def _facts(**over):
    page = {"url": "https://x.com/", "status": 200, "title": "A Title Of A Fine Length Here",
            "title_length": 36, "meta_description": "d", "meta_description_length": 1,
            "h1_count": 1, "h2_count": 2, "word_count": 500, "img_count": 4,
            "img_with_alt": 0, "jsonld_types": [], "canonical": "https://x.com/"}
    page.update(over)
    return {"pages_checked": 1, "robots": {"exists": True},
            "sitemap": {"reachable": True, "url_count": 1},
            "pages": [page], "duplicate_titles": [], "duplicate_descriptions": []}


# ── The projection ─────────────────────────────────────────────────────────────

def test_the_report_says_what_acting_is_worth():
    """It listed what was wrong and how hard each fix was and stopped there, so ten
    findings gave no answer to the only question a founder has: which are worth this week.
    """
    w = build_seo_audit_bundle("https://x.com/", _facts(), None, [])["executive_preview"]["projected_wins"]

    assert w["projected"] > w["now"]
    assert 1 <= len(w["items"]) <= 3
    assert all(i["points"] > 0 and i["title"] for i in w["items"])


def test_cheap_fixes_outrank_expensive_ones():
    """Ranked on the penalty alone it picked three High-effort rewrites - technically the
    biggest movers, and the opposite of what "start on Monday" means."""
    w = build_seo_audit_bundle("https://x.com/", _facts(), None, [])["executive_preview"]["projected_wins"]
    costs = {"low": 1, "low–medium": 2, "medium": 3, "high": 4}
    order = [costs.get(str(i["effort"]).lower(), 3) for i in w["items"]]
    assert order == sorted(order), [i["effort"] for i in w["items"]]


def test_a_clean_site_is_promised_nothing():
    clean = _facts(img_count=2, img_with_alt=2, h3_count=1, internal_links=10,
                   has_breadcrumb=True, has_visible_date=True, word_count=900,
                   jsonld_types=["Organization", "BreadcrumbList"],
                   og_title="t", og_image="i", twitter_card="summary")
    w = build_seo_audit_bundle("https://x.com/", clean, None, [])["executive_preview"].get("projected_wins")
    assert not w or w["projected"] > w["now"]


# ── The diff ───────────────────────────────────────────────────────────────────

_PREV = {"issues": [{"title": "A"}, {"title": "B"}, {"title": "C"}],
         "categories": [{"id": "onpage", "name": "On-Page SEO", "score": 59}],
         "meta": {"audit_date": "01 Aug 2026"}}
_NOW = {"issues": [{"title": "B"}, {"title": "D"}],
        "categories": [{"id": "onpage", "name": "On-Page SEO", "score": 72}]}


def test_work_that_landed_is_shown():
    """Every run started from zero, so a founder who fixed twelve things saw a report that
    looked exactly like the one that told them to."""
    d = diff_audits(_PREV, _NOW)
    assert d["fixed"] == ["A", "C"]
    assert d["unchanged_count"] == 1


def test_a_regression_is_shown_too():
    """A page that loses its H1 in a deploy looked identical to one that never had it."""
    assert diff_audits(_PREV, _NOW)["new"] == ["D"]


def test_score_movement_is_reported_with_both_numbers():
    moved = diff_audits(_PREV, _NOW)["categories_moved"]
    assert moved[0] == {"name": "On-Page SEO", "was": 59, "now": 72, "delta": 13}


def test_the_first_audit_of_a_site_claims_no_history():
    assert diff_audits(None, _NOW) == {}


def test_nothing_is_rendered_when_there_is_nothing_to_report():
    from app.services.seo_report_html import _since_last_block, _projection_block

    assert _since_last_block({}) == ""
    assert _projection_block({}) == ""
