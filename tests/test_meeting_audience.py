"""Who was in the room, and therefore who may be told about it.

The failure this exists to prevent is one-way: a conversation with a client, a candidate
or an investor summarised into a channel the whole team reads. It is instant, everybody
sees it at once, and there is no unpost.

So the tests are almost all about the gate being CLOSED - the open case is one line and
the closed cases are everything else. That asymmetry is deliberate: the cost of holding
something back is one person reading it themselves, and the cost of the other mistake has
no ceiling.
"""

from app.services.scheduling.meeting_audience import (
    FOUNDER_ONLY, NOBODY, TEAM, classify, company_domains, may_broadcast,
)

CO = {"name": "Agentra", "website": "https://www.agentra.live"}
OWNER = "rahul@agentra.live"


# ── Reading the company's own domain ─────────────────────────────────────────

def test_the_website_and_the_owners_address_both_count():
    assert company_domains(CO, OWNER) == {"agentra.live"}
    assert company_domains({}, "rahul@acme.io") == {"acme.io"}
    assert company_domains({"website": "agentra.live"}, "") == {"agentra.live"}


def test_a_founder_on_gmail_does_not_make_gmail_a_colleague():
    """Otherwise every gmail address on earth becomes internal - which is most clients."""
    assert company_domains({}, "someone@gmail.com") == set()
    assert company_domains({"website": "https://mysite.com"}, "me@gmail.com") == {"mysite.com"}


# ── Open: the only case that reaches a channel ───────────────────────────────

def test_an_all_internal_meeting_may_be_posted():
    out = classify(CO, ["dev@agentra.live", "ops@agentra.live"], OWNER)

    assert out["audience"] == TEAM
    assert out["external"] == []
    assert may_broadcast(CO, ["dev@agentra.live"], OWNER) is True


# ── Closed: everything else ──────────────────────────────────────────────────

def test_one_outsider_is_enough():
    out = classify(CO, ["dev@agentra.live", "buyer@acme.com"], OWNER)

    assert out["audience"] == FOUNDER_ONLY
    assert out["external"] == ["buyer@acme.com"]
    assert "outside the company" in out["why"]


def test_a_client_on_gmail_is_still_a_client():
    """The common shape, and the one a domain check gets right and a keyword never would."""
    assert may_broadcast(CO, ["someclient@gmail.com"], OWNER) is False


def test_no_recorded_domain_means_nothing_is_shareable():
    """Nothing to compare against - so everyone is an unknown."""
    out = classify({}, ["someone@anywhere.com"], "")

    assert out["audience"] == FOUNDER_ONLY
    assert "can't tell who is internal" in out["why"]


def test_a_meeting_with_nobody_on_it_tells_nobody():
    out = classify(CO, [], OWNER)
    assert out["audience"] == NOBODY


def test_the_owner_alone_is_not_a_meeting():
    out = classify(CO, [OWNER], OWNER)
    assert out["audience"] == NOBODY


def test_the_reason_is_carried_not_derived_later():
    """"Why did this never reach the channel?" has to be answerable from the decision."""
    out = classify(CO, ["a@acme.com", "b@acme.com", "c@acme.com"], OWNER)

    assert "a@acme.com" in out["why"] and "2 more" in out["why"]


def test_case_and_spacing_do_not_change_the_answer():
    assert may_broadcast(CO, ["  DEV@Agentra.LIVE  "], "Rahul@Agentra.live") is True
    assert may_broadcast(CO, ["  Buyer@ACME.com "], OWNER) is False


def test_junk_in_the_attendee_list_is_ignored_not_trusted():
    out = classify(CO, [None, "", "   ", "dev@agentra.live"], OWNER)
    assert out["audience"] == TEAM


# ── The gate where it is actually applied ────────────────────────────────────

def _prep(monkeypatch, attendees):
    """MeetingPrepService with only the audience question wired for real."""
    from app.services.scheduling.meeting_prep_service import MeetingPrepService

    svc = MeetingPrepService.__new__(MeetingPrepService)
    svc._owner_email = lambda company: OWNER
    return svc, {"metadata": {"attendees": attendees}}


def test_the_followup_gate_reads_the_invite(monkeypatch):
    svc, row = _prep(monkeypatch, ["dev@agentra.live"])
    assert svc._audience(CO, row)["audience"] == TEAM

    svc, row = _prep(monkeypatch, ["buyer@acme.com"])
    assert svc._audience(CO, row)["audience"] == FOUNDER_ONLY


def test_a_row_with_no_metadata_does_not_broadcast(monkeypatch):
    from app.services.scheduling.meeting_prep_service import MeetingPrepService

    svc = MeetingPrepService.__new__(MeetingPrepService)
    svc._owner_email = lambda company: OWNER

    assert svc._audience(CO, {})["audience"] == NOBODY


def test_broadcast_false_skips_slack_and_nothing_else(monkeypatch):
    """The founder still gets a private meeting everywhere they read things alone."""
    import app.services.social.digest_delivery as dd

    posted = []
    monkeypatch.setattr(dd, "open_chat_thread", lambda *a, **k: "s1")
    monkeypatch.setattr(dd, "owner_email", lambda owner_id: "")
    monkeypatch.setattr(dd, "owner_phone", lambda owner_id: "")
    import app.services.social.slack_service as slack
    monkeypatch.setattr(slack, "notify", lambda *a, **k: posted.append(a))

    sent = dd.deliver("co1", {"name": "Agentra", "owner_id": ""}, "body",
                      header="h", subject="s", save_in_app=False, broadcast=False)

    assert sent["slack"] is False
    assert posted == []
    assert sent["chat"] is True          # still reaches them, still answerable
