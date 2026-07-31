"""An argument the model chose is an assumption, not an instruction."""

from app.agents.marketing.content_base import ContentBaseAgent


class _Agent(ContentBaseAgent):
    def __init__(self, task):
        self._task = task


def test_what_the_founder_wrote_is_recognised():
    a = _Agent('write a landing page offering a free 30-day trial to BI teams')
    assert a._founder_supplied("free 30-day trial")
    assert a._founder_supplied("BI teams")


def test_case_and_spacing_do_not_hide_the_founders_words():
    a = _Agent("Write a landing page   offering a  Free 30-Day Trial")
    assert a._founder_supplied("free 30-day   trial")


def test_what_the_model_filled_in_is_not():
    """"write a landing page for nucleoanalytics.com" named no offer and no audience, so
    both were invented from the brand name - "free 30-day trial" for "BI pros" - and a
    digital marketing agency was handed a dashboard-product page."""
    a = _Agent("write a landing page for https://nucleoanalytics.com")
    assert not a._founder_supplied("Free 30-day trial")
    assert not a._founder_supplied("Data analysts, BI pros, and growth leaders")


def test_an_empty_argument_is_never_treated_as_supplied():
    a = _Agent("write a landing page for https://nucleoanalytics.com")
    assert not a._founder_supplied("")
    assert not a._founder_supplied("   ")


def test_no_task_text_means_nothing_can_be_claimed_as_supplied():
    """Without the request in hand, assuming the founder said it is the unsafe direction."""
    a = _Agent("")
    assert not a._founder_supplied("free 30-day trial")
