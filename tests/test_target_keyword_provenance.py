"""A keyword the founder typed is a decision; one we chose is an assumption."""

from app.agents.marketing.seo_specialist import SeoSpecialist


class _Agent(SeoSpecialist):
    def __init__(self, task, derived="digital marketing agency"):
        self._task, self._derived = task, derived

    def _keyword_from_page(self, page_text, page):
        return self._derived


_COPY = "we deliver digital marketing, seo, google ads and web development " * 30
_PAGE = {"title": "Digital Marketing & Technology Company | Nucleo Analytics",
         "h1_text": "Driving Growth Through Digital Marketing & Technology"}


def test_an_invented_keyword_is_replaced_by_the_pages_own_subject():
    """Asked only to "optimize the homepage content", one was invented from the brand name -
    "Nucleo Analytics" became "data analytics platform" - and a digital marketing agency was
    told its title, H1, meta and opening paragraph all failed to mention a business it is
    not in."""
    agent = _Agent("optimize the homepage content of https://nucleoanalytics.com")
    kw, note = agent._resolve_target_keyword("data analytics platform", _COPY, _PAGE)

    assert kw == "digital marketing agency"
    assert "data analytics platform" in note and "was assumed" in note
    assert "repositioning" in note        # the founder is told what asking for it would mean


def test_a_keyword_the_founder_typed_is_left_alone():
    """However odd it looks - targeting something the page does not yet rank for is exactly
    what optimisation is for."""
    agent = _Agent('optimize https://nucleoanalytics.com for "data analytics platform"')
    kw, note = agent._resolve_target_keyword("data analytics platform", _COPY, _PAGE)
    assert kw == "data analytics platform"
    assert note == ""


def test_the_founders_wording_is_matched_regardless_of_case_and_spacing():
    agent = _Agent("Optimize   the  page  for   Data Analytics Platform  please")
    kw, _ = agent._resolve_target_keyword("data analytics platform", _COPY, _PAGE)
    assert kw == "data analytics platform"


def test_no_page_copy_means_no_substitution():
    """With nothing read there is no better keyword to offer, and guessing twice is worse."""
    agent = _Agent("optimize the homepage")
    kw, note = agent._resolve_target_keyword("data analytics platform", "", _PAGE)
    assert kw == "data analytics platform" and note == ""


def test_a_guess_that_matches_the_page_passes_through_quietly():
    agent = _Agent("optimize the homepage", derived="digital marketing agency")
    kw, note = agent._resolve_target_keyword("Digital Marketing Agency", _COPY, _PAGE)
    assert note == ""                      # nothing to correct, so nothing is said


def test_a_failed_derivation_does_not_break_the_run():
    class _Broken(_Agent):
        def _keyword_from_page(self, page_text, page):
            return ""

    kw, note = _Broken("optimize the homepage")._resolve_target_keyword(
        "data analytics platform", _COPY, _PAGE)
    assert kw == "data analytics platform" and note == ""
