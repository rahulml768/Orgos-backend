"""A founder types their number the way they say it. Meta sends it the way it dials.

Reported from the running product: WhatsApp was set up correctly end to end - webhook
verified, `messages` subscribed, app published - and Alex never answered. Nothing errored.
The profile held `7307835248`, the ten digits an Indian founder writes down; Meta delivers
`917307835248`. An exact match found nobody, the message was dropped as coming from a
stranger, and every screen in the product looked fine.

The fix lets the shorter number be the tail of the longer one. That is loose on purpose,
and it is safe because of what already happens on a tie: two profiles claiming one number
makes the gateway refuse to guess. A near-collision costs one message; guessing would put
someone inside another company's workspace.
"""

import pytest

from app.messaging.gateway import _MIN_NATIONAL_DIGITS, _same_number

#: What Meta actually delivers: full international, no plus.
INCOMING = "917307835248"


@pytest.mark.parametrize("stored,label", [
    ("917307835248", "stored in full"),
    ("7307835248", "stored the way it is spoken - no country code"),
])
def test_the_same_person_is_found_however_they_wrote_it(stored, label):
    assert _same_number(stored, INCOMING) is True, label


def test_a_different_number_of_the_same_length_is_not_a_match():
    assert _same_number("9999999999", INCOMING) is False


def test_a_fragment_too_short_to_be_a_number_is_not_a_match():
    """Otherwise the last few digits of anybody's number would claim the message."""
    assert _same_number("35248", INCOMING) is False
    assert len("35248") < _MIN_NATIONAL_DIGITS


def test_a_blank_profile_number_claims_nothing():
    assert _same_number("", INCOMING) is False
    assert _same_number(INCOMING, "") is False


def test_it_works_whichever_side_carries_the_country_code():
    """A profile stored in full and a delivery without one is the same question mirrored."""
    assert _same_number("917307835248", "7307835248") is True


def test_two_profiles_claiming_one_number_are_refused_rather_than_guessed(monkeypatch):
    """The looser match is only safe because of this. Whoever answers first would
    otherwise get to read another company's books through Alex."""
    from app.messaging.gateway import MessagingGateway

    monkeypatch.setattr(MessagingGateway, "_profiles_with_phone",
                        staticmethod(lambda number: ["user-a", "user-b"]))
    assert MessagingGateway._owner_for_number(INCOMING) is None

    monkeypatch.setattr(MessagingGateway, "_profiles_with_phone",
                        staticmethod(lambda number: ["user-a"]))
    assert MessagingGateway._owner_for_number(INCOMING) == "user-a"
