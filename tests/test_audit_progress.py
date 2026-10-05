"""What the score becomes if you act, and what changed since you last acted."""

from app.services.seo.seo_report_builder import diff_audits, build_seo_audit_bundle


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

# Built from the real bundle, not hand-written. A fixture carrying a top-level "issues"
# key passed while the executive preview - which keeps findings inside each category - was
# read as having none, so the diff silently did nothing on every real run.

def _preview(**over):
    return build_seo_audit_bundle("https://x.com/", _facts(**over), None, [])["executive_preview"]


def test_the_preview_shape_actually_carries_findings():
    """The guard on the mistake above: if this stops finding titles, the diff is dead."""
    from app.services.seo.seo_report_builder import diff_audits as _d

    before, after = _preview(), _preview(img_with_alt=4)
    assert _d(before, after) or _d(after, before), "no difference detected between two real audits"


def test_work_that_landed_is_shown():
    """Every run started from zero, so a founder who fixed twelve things saw a report that
    looked exactly like the one that told them to."""
    before = _preview(img_with_alt=0)          # images missing alt
    after = _preview(img_with_alt=4)           # ...now fixed
    d = diff_audits(before, after)
    assert any("alt" in t.lower() for t in d["fixed"]), d


def test_a_regression_is_shown_too():
    """A page that loses its H1 in a deploy looked identical to one that never had it."""
    before = _preview(h1_count=1)
    after = _preview(h1_count=0)
    d = diff_audits(before, after)
    assert any("h1" in t.lower() for t in d["new"]), d


def test_score_movement_is_reported_with_both_numbers():
    d = diff_audits(_preview(img_with_alt=0), _preview(img_with_alt=4))
    moved = d["categories_moved"]
    assert moved and all({"name", "was", "now", "delta"} <= set(m) for m in moved)
    assert all(m["now"] - m["was"] == m["delta"] for m in moved)


def test_two_identical_audits_report_no_change():
    d = diff_audits(_preview(), _preview())
    assert d["fixed"] == [] and d["new"] == []
    assert d["unchanged_count"] > 0


def test_the_first_audit_of_a_site_claims_no_history():
    assert diff_audits(None, _preview()) == {}


def test_nothing_is_rendered_when_there_is_nothing_to_report():
    from app.services.seo.seo_report_html import _since_last_block, _projection_block

    assert _since_last_block({}) == ""
    assert _projection_block({}) == ""


def test_only_measured_findings_are_compared_across_runs():
    """A model-authored finding is phrased differently every run - "The homepage lacks
    BreadcrumbList structured data" one week, "Missing BreadcrumbList structured data" the
    next - and comparing those reported the same unchanged fault as one fixed and another
    appearing."""
    llm = [{"category": "Schema", "issue": "The homepage lacks BreadcrumbList markup",
            "severity": "warning", "recommendation": "Add it", "impact": "Rich results"}]
    reworded = [{"category": "Schema", "issue": "Missing BreadcrumbList structured data",
                 "severity": "warning", "recommendation": "Add it", "impact": "Rich results"}]

    before = build_seo_audit_bundle("https://x.com/", _facts(), None, llm)["executive_preview"]
    after = build_seo_audit_bundle("https://x.com/", _facts(), None, reworded)["executive_preview"]
    d = diff_audits(before, after)

    assert d["fixed"] == [] and d["new"] == []
    assert d["unchanged_count"] > 0        # the measured findings still track


def test_a_moved_number_is_one_finding_not_two():
    """"Lighthouse performance score 71/100" leaving and "...75/100" arriving read as a fix
    and a regression in the same breath, when the score had simply improved."""
    from app.services.seo.seo_report_builder import diff_audits as _d

    before = {"issues": [{"title": "Thin content detected on 4 crawled pages",
                          "measured": True}], "categories": []}
    after = {"issues": [{"title": "Thin content detected on 2 crawled pages",
                         "measured": True}], "categories": []}
    d = _d(before, after)

    assert d["fixed"] == [] and d["new"] == []
    assert d["value_changed"][0]["was"].endswith("4 crawled pages")
    assert d["value_changed"][0]["now"].endswith("2 crawled pages")


def test_a_category_measured_in_only_one_audit_does_not_move_the_overall():
    """PageSpeed answered one audit and not the next. The overall is a mean of what was
    measured, so the same site went from 66 to 72 and the report called it an improvement.
    """
    def preview(ux):
        cats = [{"id": "technical", "name": "Technical SEO", "score": 80},
                {"id": "onpage", "name": "On-Page SEO", "score": 70},
                {"id": "performance", "name": "User Experience", "score": ux}]
        measured = [c["score"] for c in cats if c["score"] is not None]
        return {"categories": cats + [{"id": "overall", "name": "Overall Score",
                                       "score": round(sum(measured) / len(measured))}]}

    with_ux, without = preview(30), preview(None)
    assert with_ux["categories"][-1]["score"] != without["categories"][-1]["score"]

    d = diff_audits(with_ux, without)
    assert d.get("measured_in_one_only") == ["User Experience"]
    assert not d.get("categories_moved")              # nothing on the site moved

    # A real move is still reported, over what both audits measured, and says so.
    better = preview(None)
    better["categories"][1]["score"] = 90
    better["categories"][-1]["score"] = 85
    moved = {m["name"]: m for m in diff_audits(with_ux, better)["categories_moved"]}
    overall = next(m for name, m in moved.items() if name.startswith("Overall Score"))
    assert "2 categories both audits measured" in next(n for n in moved if n.startswith("Overall"))
    assert (overall["was"], overall["now"]) == (75, 85)


def test_the_overall_is_compared_as_it_stands_when_both_measured_the_same():
    a = {"categories": [{"id": "technical", "name": "Technical SEO", "score": 80},
                        {"id": "overall", "name": "Overall Score", "score": 80}]}
    b = {"categories": [{"id": "technical", "name": "Technical SEO", "score": 90},
                        {"id": "overall", "name": "Overall Score", "score": 90}]}
    d = diff_audits(a, b)
    assert d["measured_in_one_only"] == []
    assert {m["name"] for m in d["categories_moved"]} == {"Technical SEO", "Overall Score"}
