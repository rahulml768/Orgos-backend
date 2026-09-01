"""Repeating an alt is not the same as it being generic."""

from app.services.seo.seo_report_builder import build_seo_audit_bundle


def _facts(alts):
    return {
        "pages_checked": 1, "robots": {"exists": True},
        "sitemap": {"reachable": True, "url_count": 1},
        "pages": [{"url": "https://nucleoanalytics.com/", "status": 200,
                   "title": "A Title Of A Perfectly Fine Length", "title_length": 34,
                   "meta_description": "d", "meta_description_length": 1, "h1_count": 1,
                   "h2_count": 2, "word_count": 500, "img_count": 6, "img_with_alt": 6,
                   "duplicate_alt_values": alts, "jsonld_types": [],
                   "canonical": "https://nucleoanalytics.com/"}],
        "duplicate_titles": [], "duplicate_descriptions": [],
    }


def _alt_issue(alts):
    issues = build_seo_audit_bundle("https://nucleoanalytics.com/", _facts(alts), None, [])["issues"]
    return next((i for i in issues if "alt text repeated" in i["title"].lower()), None)


def test_a_persons_name_on_their_photo_is_not_generic():
    """A testimonial card reused across the site put "Austin Patton" and "Tom Sawyer" under
    a heading calling them generic labels that provide little context, advising alt text be
    written from the image's subject. On a photograph of Austin Patton, that IS the subject.
    """
    assert _alt_issue(["Austin Patton", "Jamil Gonzales", "Tom Sawyer"]) is None


def test_the_brand_name_pasted_onto_every_image_is_generic():
    """However it is spaced - the site is nucleoanalytics.com and writes itself "Nucleo
    Analytics", so matching word by word missed the clearest case of all."""
    issue = _alt_issue(["nucleo analytics"])
    assert issue is not None and "nucleo analytics" in issue["evidence"]


def test_placeholders_and_filename_fragments_are_generic():
    issue = _alt_issue(["_", "_backg", "--"])
    assert issue is not None
    for v in ('"_"', '"_backg"'):
        assert v in issue["evidence"]


def test_a_descriptive_phrase_survives_alongside_a_broken_one():
    """Only the broken value is named, so the fix list stays worth reading."""
    issue = _alt_issue(["_", "Organic Traffic Growth icon"])
    assert issue is not None
    assert "Organic Traffic Growth icon" not in issue["evidence"]


def test_the_advice_matches_what_is_wrong():
    """Told to "write alt from the image's subject" when the alt already was the subject,
    the reader has no action to take."""
    issue = _alt_issue(["nucleo analytics"])
    assert "decorative" in issue["recommendation"]
    assert "brand name" in issue["recommendation"]
