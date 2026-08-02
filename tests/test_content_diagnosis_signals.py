"""Two signals the content diagnosis was reading wrong, on any site.

A 3,564-word article - one of the longest on its site - came back with two CAUSES: it was
"128 words below the median of top-ranking pages", and it had "only 1 question heading,
fewer than most competitors". The first was a 3.5% gap inside a four-page sample; the second
counted the crawler's eight-heading sample, which the site's footer had filled.
"""

from app.agents.marketing.seo_specialist import SeoSpecialist


def _sig(html, page=None):
    return SeoSpecialist._page_signals_for_diag(html, page or {"jsonld_types": []})


def test_question_headings_are_counted_over_the_whole_page():
    """h2_sample is capped at eight and a footer usually gets there first, so the FAQ's
    questions - the whole reason the section exists - sat below the cut."""
    footer_first = "".join(f"<h2>{label}</h2>" for label in
                           ("Quick Links", "Services", "Policy", "Contact Info",
                            "Frequently Asked Questions"))
    body = ("<h2>What Is White Label SEO?</h2><h3>How much does it cost?</h3>"
            "<h3>Who owns the client relationship?</h3><h2>Closing thoughts</h2>")
    sig = _sig(footer_first + body)
    assert sig["question_headings"] == 3

    # The sample the crawler stores would have found only the first one.
    sampled = [SeoSpecialist and h for h in
               ("Quick Links", "Services", "Policy", "Contact Info",
                "Frequently Asked Questions", "What Is White Label SEO?")]
    assert sum(1 for h in sampled if h.endswith("?")) == 1


def test_headings_are_read_the_same_way_whatever_the_markup():
    """Attributes, nested tags and line breaks are how real pages write headings."""
    html = ('<h2 class="faq__q" data-x="1">\n  Is <strong>white label</strong> SEO '
            'profitable?\n</h2><h3 id="q2">Does it scale?</h3><h2>Pricing</h2>')
    assert _sig(html)["question_headings"] == 2


def test_a_page_inside_the_range_of_its_competitors_is_not_short():
    """The case that broke: 3,564 words against a 3,200-4,100 spread produced a HIGH-priority
    action to add 150-200 words. A median over four pages cannot support that."""
    v = SeoSpecialist._length_verdict(3564, [3200, 3600, 3692, 4100])
    assert v["shorter_than_every_ranking_page"] is False
    assert v["length_deficit"] is None
    assert "not what separates this page" in v["length_verdict"]


def test_a_genuinely_short_page_is_still_called_short():
    v = SeoSpecialist._length_verdict(800, [3200, 3600, 3692, 4100])
    assert v["shorter_than_every_ranking_page"] is True
    assert v["length_deficit"] == 2400


def test_the_verdict_carries_no_word_count_of_its_own():
    """It has to read the same way for a 400-word product page as for a 4,000-word guide,
    on any site - so the comparison set is the only yardstick."""
    thin = SeoSpecialist._length_verdict(120, [400, 520, 610])
    assert thin["shorter_than_every_ranking_page"] is True
    assert thin["length_deficit"] == 280

    fine = SeoSpecialist._length_verdict(560, [400, 520, 610])
    assert fine["shorter_than_every_ranking_page"] is False

    # A long page against long competitors is judged by the same rule.
    long_ok = SeoSpecialist._length_verdict(4000, [3200, 3600, 4100])
    assert long_ok["shorter_than_every_ranking_page"] is False


def test_no_comparison_set_produces_no_verdict_either_way():
    """Nothing was measured, so there is no deficit to report - and none is invented."""
    v = SeoSpecialist._length_verdict(1500, [])
    assert v["length_deficit"] is None
    assert v["shorter_than_every_ranking_page"] is False
    assert "no ranking pages" in v["length_verdict"]

    one = SeoSpecialist._length_verdict(900, [1400])
    assert one["length_deficit"] == 500
    assert "the one ranking page" in one["length_verdict"]
