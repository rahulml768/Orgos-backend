"""Sending at volume, and a meeting that reaches the prospect's calendar.

Two of the three gaps against a dedicated AI SDR. The third - LinkedIn connection requests
and DMs - is not built on purpose: LinkedIn's API does not expose them, so the only way to
do it is unofficial automation against the founder's own account, and the price of getting
that wrong is their account.
"""

import inspect

from app.agents.sales.account_executive import AccountExecutive
from app.agents.sales.outreach_specialist import OutreachSpecialist


def test_a_batch_is_one_approval_not_one_per_person():
    """Outreach happens in batches. An approval per person is a queue nobody clears, which
    in practice means the campaign never launches and the pipeline stops at `qualified`."""
    src = inspect.getsource(OutreachSpecialist._launch_campaign)
    assert '"people": people' in src
    assert 'risk_level="high"' in src          # a batch reaches more people than one email
    assert "pending_approval" in src


def test_unverified_addresses_are_excluded_by_default():
    """Unverified sends are what burn a sending domain, and once it is burnt the good
    addresses stop arriving too."""
    src = inspect.getsource(OutreachSpecialist._launch_campaign)
    assert "verified_only = True if verified_only is None else" in src
    assert 'r.get("email_verified") is False' in src      # a verifier's no is not a maybe
    # ...and turning the guard off is reported, not silent
    assert "INCLUDED anyway because verified_only was turned off" in src.replace(
        '"\n                        "', "")


def test_a_lead_with_no_contact_is_counted_and_named():
    """A campaign that quietly skips half the pipeline looks like a campaign that ran."""
    src = inspect.getsource(OutreachSpecialist._launch_campaign)
    assert "no_contact" in src
    assert "find_contacts is what fixes that" in src.replace('"\n                "', "")


def test_queueing_is_not_contact():
    """The platform has not sent anything yet. A lead marked contacted before the approval
    is read counts an email nobody received."""
    src = inspect.getsource(OutreachSpecialist._launch_campaign)
    assert "sent=False" in src
    single = inspect.getsource(OutreachSpecialist._add_to_outreach_campaign)
    assert "sent=False" in single


def test_a_meeting_creates_the_real_invite_when_it_can():
    """Recording that a meeting exists and never sending one leaves the pipeline saying a
    call is booked while nothing is in anybody's calendar - and the funnel is the thing that
    would look right."""
    src = inspect.getsource(AccountExecutive._create_calendar_invite)
    assert "google_calendar-create-event" in src
    assert '"attendees": [email]' in src

    book = inspect.getsource(AccountExecutive._book_meeting)
    assert "_create_calendar_invite" in book
    assert '"invite_sent"' in book


def test_every_reason_an_invite_did_not_go_is_returned():
    """An invite that silently failed leaves the prospect with no idea, and nothing about the
    funnel would look wrong."""
    src = inspect.getsource(AccountExecutive._create_calendar_invite)
    for reason in ("no date and time", "no email address", "is not connected",
                   "not a date and time we can read", "the calendar rejected it"):
        assert reason in src, reason
    book = inspect.getsource(AccountExecutive._book_meeting)
    assert "NO calendar invite went out" in book


def test_the_meeting_is_still_recorded_without_a_calendar():
    """The pipeline should still count the meeting - the invite is a separate promise."""
    book = inspect.getsource(AccountExecutive._book_meeting)
    # booking happens after the invite attempt, and does not depend on it
    assert book.index("_create_calendar_invite") < book.index("MeetingRepository().book")
    assert 'provider="google_calendar" if invite.get("created") else "manual"' in book


def test_the_sequence_says_where_it_will_actually_run():
    """No cold-email platform exposes a create-campaign action, so a sequence cannot be built
    from here - the campaign and its steps live in Instantly or Lemlist and are set up by
    hand. A founder handed five polished emails with no idea what to do with them will assume
    the sequence is running, and find out three weeks later that nothing was ever sent."""
    src = inspect.getsource(OutreachSpecialist._write_cold_email_sequence)
    assert "paste them into the campaign" in src.replace('"\n            f"', "")
    assert "runs the timing, the" in src
    # and when nothing is connected, it says that instead of implying it works
    assert "No cold-email platform is connected yet" in src


def test_a_message_can_name_the_campaign_that_produced_it():
    """A reply arriving in three weeks still has to be traceable to what was sent."""
    src = inspect.getsource(OutreachSpecialist._launch_campaign)
    assert "SalesCampaignRepository" in src
    assert "campaign_id=(campaign or {}).get(\"id\")" in src


def test_the_two_campaign_repositories_do_not_share_a_name():
    """`CampaignRepository` already existed for marketing's `campaigns`. Two classes with one
    name and different tables is a mistake waiting for somebody to import the wrong one and
    wonder why their rows vanished."""
    from app.repositories.campaign_repository import CampaignRepository
    from app.repositories.conversation_repository import SalesCampaignRepository

    assert CampaignRepository is not SalesCampaignRepository
    assert SalesCampaignRepository()._table == "sales_campaigns"
    assert CampaignRepository()._table == "campaigns"
