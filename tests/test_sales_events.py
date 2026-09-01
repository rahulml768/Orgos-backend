"""The webhook does not call an agent.

A provider webhook that invokes one directly breaks three ways, all in production and none
of them visible: the agent errors and the event is gone because the provider already saw a
200; the provider redelivers and a real person gets two replies; and nothing can be replayed
against yesterday's traffic. So the endpoint stores and returns, and a worker does the rest.
"""

import inspect

from app.repositories.sales_event_repository import (
    BOUNCED, OPENED, PENDING, REPLY_RECEIVED, SENT, UNSUBSCRIBED)


def test_every_provider_name_lands_on_one_of_ours():
    """Smartlead, Instantly, Lemlist and Apollo each spell these differently. Mapping happens
    at the edge so the worker never learns a vendor's vocabulary."""
    from app.api.v1.sales_webhook_controller import _normalise_type

    for raw in ("reply_received", "EMAIL_REPLY", "lead_replied", "reply-received", "Reply"):
        assert _normalise_type(raw) == REPLY_RECEIVED, raw
    for raw in ("unsubscribed", "opt out", "email_unsubscribe", "Opt-Out"):
        assert _normalise_type(raw) == UNSUBSCRIBED, raw
    for raw in ("bounce", "email_bounce", "BOUNCED"):
        assert _normalise_type(raw) == BOUNCED, raw


def test_an_unmapped_event_is_refused_rather_than_queued():
    """Storing it would mean a queue full of things no handler will ever pick up."""
    from app.api.v1.sales_webhook_controller import _normalise_type, receive

    assert _normalise_type("some_new_thing") is None
    src = inspect.getsource(receive)
    assert '"stored": False' in src
    assert "event type not recognised" in src


def test_the_endpoint_does_nothing_but_store():
    """No lead lookup, no conversation, no agent - everything it does inside the request is
    something that can fail while the provider is already being told 200."""
    from app.api.v1 import sales_webhook_controller as c

    src = inspect.getsource(c)
    for forbidden in ("LeadRepository", "ConversationRepository", "agent_for", "Worker"):
        assert forbidden not in src, forbidden
    assert "_events.record" in src


def test_a_duplicate_delivery_is_reported_as_one():
    """A provider retrying is normal, and an endpoint that calls every arrival fresh hides
    the one case worth watching: the same event arriving over and over because our 200 is not
    reaching them."""
    from app.api.v1.sales_webhook_controller import receive
    from app.repositories.sales_event_repository import SalesEventRepository

    assert "duplicate" in inspect.getsource(receive)
    # The repository treats a unique-index collision as the index working, not a failure.
    src = inspect.getsource(SalesEventRepository.record)
    assert '"duplicate": True' in src
    assert '"ok": True' in src


def test_an_attempt_is_counted_before_the_work_not_after():
    """A worker that dies mid-event must not leave a row looking untouched - it would be
    retried forever with nothing to show why."""
    from app.repositories.sales_event_repository import SalesEventRepository
    from app.services.outreach.sales_event_worker import SalesEventWorker

    assert "attempts + 1" in inspect.getsource(SalesEventRepository.claim)
    run = inspect.getsource(SalesEventWorker.run_once)
    assert run.index("claim(") < run.index("_handle(")
    assert "MAX_ATTEMPTS" in run


def test_the_worker_calls_no_agent():
    """An agent that writes back to a human comes next, and is built on top of this - so if a
    duplicate reply ever goes out, we already know it was not the plumbing."""
    from app.services.outreach import sales_event_worker as w

    src = inspect.getsource(w)
    for forbidden in ("agent_for", "llm_json", "_llm", "OutreachSpecialist"):
        assert forbidden not in src, forbidden


def test_a_reply_moves_the_lead_and_the_conversation_does_not():
    """Two statuses, one writer each. They drift the moment the conversation starts setting
    the stage."""
    from app.services.outreach.sales_event_worker import SalesEventWorker

    src = inspect.getsource(SalesEventWorker._handle)
    assert 'advance_stage(lead["id"], company_id, "replied"' in src
    # the conversation is only touched, never advanced
    assert "_conversations.advance" not in src


def test_an_unfiled_unsubscribe_is_loud():
    """The one failure with a legal consequence. A bounce for an unknown lead can be ignored;
    an opt-out cannot."""
    from app.repositories.sales_event_repository import FAILED, IGNORED
    from app.services.outreach.sales_event_worker import SalesEventWorker

    src = inspect.getsource(SalesEventWorker._handle)
    unsub = src[src.index("UNSUBSCRIBED"):src.index("REPLY_RECEIVED")]
    assert "FAILED" in unsub and "nothing was recorded" in unsub
    bounce = src[src.index("BOUNCED"):]
    assert "IGNORED" in bounce


def test_a_lead_is_never_matched_by_company_name():
    """A provider hands back whatever we gave it. Matching a human reply to the wrong company
    is worse than not matching it at all."""
    from app.services.outreach.sales_event_worker import SalesEventWorker

    src = inspect.getsource(SalesEventWorker._lead_for)
    assert "find_by_email" in src
    assert "company_name" not in src
    assert "find_by_domain" not in src
