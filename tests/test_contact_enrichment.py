"""Company to a person you can actually email.

Research produces companies; a send needs a named human with a working address. The bridge
existed - Apollo finds people by role, Hunter verifies addresses - and was wired only into
marketing, so an outbound lead list stopped at the company and the funnel could be built and
never fed: send_outreach_email had nobody to send to.
"""

import inspect

from app.agents.sales.sdr import SalesDevelopmentRep
from app.services.outreach.prospect_enrichment_service import ProspectEnrichmentService


def test_a_contact_lands_on_the_company_lead_not_a_new_row():
    """A second row for the person would mean one company counted twice in every funnel
    number, and the stage the first row carries - researched, qualified, contacted - would be
    left behind on the copy nobody is working."""
    src = inspect.getsource(ProspectEnrichmentService.attach_to_lead)
    assert "find_by_domain" in src
    assert "_leads.update" in src
    assert "capture" not in src


def test_nobody_checked_is_not_the_same_as_undeliverable():
    """A send path that treats them alike either burns the sending domain or refuses
    perfectly good addresses."""
    src = inspect.getsource(ProspectEnrichmentService.attach_to_lead)
    # the None case survives the patch-cleaning that drops other empty fields
    assert 'or k == "email_verified"' in src

    from app.agents.sales.outreach_specialist import OutreachSpecialist

    send = inspect.getsource(OutreachSpecialist._send_outreach_email)
    assert 'is True' in send and 'is False' in send
    assert "not checked" in send


def test_an_unverified_address_is_disclosed_not_blocked():
    """Plenty of real addresses were never checked, so refusing them all would be wrong -
    the approver is told which of the three states it is in before they click."""
    from app.agents.sales.outreach_specialist import OutreachSpecialist

    send = inspect.getsource(OutreachSpecialist._send_outreach_email)
    assert '"deliverability": deliverability' in send      # the approver sees it
    assert "blacklisted" in send
    # ...and it is not a refusal
    gate = send[send.index("deliverability ="):send.index("ApprovalService")]
    assert "return self._err" not in gate


def test_enrichment_runs_on_qualified_leads_only():
    """Every lookup costs. Buying a contact for a company already disqualified is money
    spent on a lead nobody will work."""
    src = inspect.getsource(SalesDevelopmentRep._find_contacts)
    assert 'r.get("status") == "qualified"' in src
    assert 'not r.get("email")' in src          # and not one we already found
    assert 'do_not_contact' in src


def test_no_provider_means_reading_their_own_site_rather_than_inventing():
    """The failure this whole system is built to avoid: firstname@company.com looks exactly
    like an address somebody gave us.

    No provider used to mean a refusal. It now means the company's own public pages are
    read (public_contacts) - which is still not inventing: a person is kept only if the
    page names them, and an address only if the page prints it."""
    from app.services.outreach.public_contacts import people_on

    src = inspect.getsource(SalesDevelopmentRep._find_contacts)
    assert "available_provider" in src and '"website"' in src
    page = {"url": "https://acme.io/team", "text": "Priya Nair, Chief Executive Officer",
            "links": [], "addresses": []}
    kept = people_on([page], [{"name": "Priya Nair", "title": "", "email": "priya.nair@acme.io"},
                              {"name": "Sam Carter", "title": "", "email": ""}])
    assert [c["name"] for c in kept["contacts"]] == ["Priya Nair"]
    assert kept["contacts"][0]["email"] == ""       # the page printed no address: none is given


def test_nobody_listed_is_reported_as_itself():
    """A provider having nobody listed is not the company having nobody, and the difference
    is worth reporting rather than smoothing over."""
    src = inspect.getsource(SalesDevelopmentRep._find_contacts)
    assert "no_listing" in src
    assert "not the same as having nobody" in src.replace('"\n                         f"', "")


def test_unverified_addresses_are_counted_in_the_hand_off():
    src = inspect.getsource(SalesDevelopmentRep._find_contacts)
    assert "unverified" in src
    assert "NOT verified" in src
