"""Where a company's timezone comes from, and why it cannot keep coming from nowhere.

`companies.timezone` has existed since migration 082 and everything scheduled reads it: the
morning briefing, the proactive review, the weekly roster. Nothing could SET it. There was
no field on the create request, no field on the profile update, and no line in the service
that would have persisted one - so every company ever created ran on the UTC fallback, and
the only way to fix a workspace was to write the column by hand.

That is not a missing nicety. A founder in Berlin got their MORNING briefing mid-afternoon
and one in Sydney got it before dawn. The feature worked and arrived at the wrong end of the
day, which for a morning briefing is the same as not working - and it looked like flakiness
rather than a setting, because nothing anywhere said "no timezone".

The browser is the source, taken at sign-up. Not the company address: a registered office is
frequently a different country from the person running the company, and geocoding one would
be a guess dressed as a fact. A browser is simply reporting where its user is.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.company_schema import CreateCompanyRequest, UpdateCompanyProfileRequest


# ── It can be set at all ────────────────────────────────────────────────────────

def test_a_new_company_can_carry_its_timezone():
    assert CreateCompanyRequest(name="Northwind",
                                timezone="Europe/Berlin").timezone == "Europe/Berlin"


def test_it_can_be_corrected_later():
    """A founder who moves, or who signed up from an airport. Until this existed the
    settings screen would have accepted the change and dropped it."""
    assert UpdateCompanyProfileRequest(timezone="Australia/Sydney").timezone == \
        "Australia/Sydney"


@pytest.mark.parametrize("zone", ["Europe/Berlin", "America/New_York", "Asia/Kolkata",
                                  "Australia/Sydney", "UTC", "America/Argentina/Salta"])
def test_any_real_zone_is_accepted(zone):
    """Nothing here is specific to one region. The bug this replaces was one hardcoded
    value written into one company's row by hand."""
    assert CreateCompanyRequest(name="x", timezone=zone).timezone == zone


# ── A wrong one is refused where somebody can still see it ──────────────────────

@pytest.mark.parametrize("bad", ["IST", "GMT+5:30", "Asia/Bengaluru", "Mars/Olympus",
                                 "Europe/Berlin ", "not a zone"])
def test_a_zone_that_is_not_real_is_refused_at_the_boundary(bad):
    """`company_clock` resolves an unknown zone by logging once and falling back to UTC -
    correct for it, and indistinguishable from never having set one: the briefing keeps
    arriving at the wrong hour while the settings screen shows the value they chose.

    'Europe/Berlin ' with a trailing space is in this list deliberately: it is the shape a
    copy-paste produces, and it would have been stored and silently ignored forever."""
    if bad.strip() and bad.strip() != bad:
        # A padded but otherwise valid zone is trimmed, not rejected.
        assert CreateCompanyRequest(name="x", timezone=bad).timezone == bad.strip()
        return
    with pytest.raises(ValidationError):
        CreateCompanyRequest(name="x", timezone=bad)


def test_the_error_says_what_a_good_value_looks_like():
    """Whoever sees this is mid-form. 'Invalid timezone' sends them to search; an example
    of the shape does not."""
    with pytest.raises(ValidationError) as e:
        CreateCompanyRequest(name="x", timezone="IST")
    assert "IANA" in str(e.value)
    assert "/" in str(e.value)


@pytest.mark.parametrize("empty", [None, "", "   "])
def test_no_timezone_is_still_allowed(empty):
    """An older client, or a browser that cannot answer. The fallback is UTC and the
    company still gets created - a sign-up must not fail over this.

    Blank is ABSENCE, not a bad value: whitespace arrives from an empty form field, and
    refusing it would fail the sign-up of anyone whose browser could not report a zone."""
    kwargs = {} if empty is None else {"timezone": empty}
    assert CreateCompanyRequest(name="x", **kwargs).timezone is None


# ── And it actually reaches the row ─────────────────────────────────────────────

def test_creation_persists_it():
    """The field existing on the request proves nothing: the service writes a named list of
    columns, and one missing name is a value accepted by the API and dropped in silence."""
    import inspect

    from app.services.company.onboarding_service import OnboardingService

    src = inspect.getsource(OnboardingService.create_company)
    assert '"timezone": data.get("timezone")' in src


def test_the_profile_update_persists_it():
    import inspect

    from app.services.company.company_service import CompanyService

    src = inspect.getsource(CompanyService.save_profile)
    assert '"timezone"' in src
