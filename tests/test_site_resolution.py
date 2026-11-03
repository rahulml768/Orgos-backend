"""Which site a tool works on - and saying so when it had to guess."""

from app.agents.marketing.seo_specialist import SeoSpecialist


class _Agent(SeoSpecialist):
    def __init__(self, task, own="https://agentra.live"):
        self._task, self._own = task, own

    def _known_domain(self):
        return self._own

    def _looks_like_name_guess(self, url, own):
        return False


def test_a_bare_hostname_in_the_request_is_the_target():
    """People write "audit nucleoanalytics.com", not "https://nucleoanalytics.com/".
    Requiring the scheme sent that request to our own site, and the report came back
    titled with our domain, about our pages."""
    a = _Agent("optimize content for nucleoanalytics.com")
    assert a._url_in_task() == "https://nucleoanalytics.com"
    assert a._site_for({}) == "https://nucleoanalytics.com"
    assert not a._site_was_assumed


def test_a_full_url_still_wins_over_a_bare_host():
    a = _Agent("audit https://nucleoanalytics.com/services/ and ignore example.com")
    assert a._url_in_task() == "https://nucleoanalytics.com/services/"


def test_ordinary_sentence_punctuation_is_not_a_hostname():
    for task in ("optimize content. now please", "check the copy, then report"):
        assert _Agent(task)._url_in_task() == "", task


def test_a_filename_is_not_a_hostname():
    assert _Agent("optimize the copy in brief.md")._url_in_task() == ""


def test_falling_back_to_our_own_site_is_recorded():
    """A brand with no resolvable domain still falls back - guessing "<brand>.com" would be
    worse - but silently, that answered "optimize content for nucleoanalytics" with a
    report about our own pages."""
    a = _Agent("optimize content for nucleoanalytics")
    assert a._site_for({}) == "https://agentra.live"
    assert a._site_was_assumed == "https://agentra.live"


def test_an_explicit_argument_beats_everything_and_assumes_nothing():
    a = _Agent("optimize content for nucleoanalytics")
    assert a._site_for({"domain": "https://client.example"}) == "https://client.example"
    assert not a._site_was_assumed


def test_the_assumption_flag_resets_between_calls():
    """A stale flag would make a later, correctly-targeted run disclose a guess it never
    made."""
    a = _Agent("optimize content for nucleoanalytics")
    a._site_for({})
    assert a._site_was_assumed
    a._site_for({"domain": "https://client.example"})
    assert not a._site_was_assumed
