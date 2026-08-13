"""Sending as the address the customer actually wrote to.

The inbound flow spends four of its six steps working out one thing: which of the founder's
addresses a reply may leave from. A customer wrote to info@; an answer from rahul@ breaks
their thread and reads as a stranger joining a conversation they were never part of.

All of that was decorative, because the send never carried the address. Gmail's behaviour
when you do not name a sender is not to fail - it is to use the account's primary address,
which looks exactly like success. So the failure this whole feature is built to prevent was
the default, silently, on every reply.

The two backends are not equal here and the difference is not cosmetic:

    composio    declares `from_email` - "Use this to send from a verified alias configured
                in Gmail's 'Send mail as' settings". Verified against the live tool schema.
    pipedream   has no such prop, and its gmail prop map drops unknown keys. A sender
                passed to it disappears and the mail goes out from the primary address.

Which is why the Pipedream path refuses instead of sending. A caller that named a sender
named it because sending from another one is wrong, and "we could not, so we used the
default" is how the wrong address reaches a customer.
"""

from __future__ import annotations

import asyncio

import pytest

from app.services.integration_action_service import IntegrationActionService, _sender_in

PIPEDREAM_ROW = {"id": "i-1", "provider": "gmail", "status": "connected",
                 "connection_id": "c-1", "account_ref": "", "config": {}}


class _Repo:
    """Only what execute() asks of it."""

    def __init__(self, row):
        self.row = row

    def get_by_company_and_provider(self, company_id, provider):
        return self.row

    def get_account(self, company_id, provider, account_ref):
        return self.row


@pytest.fixture
def pipedream(monkeypatch):
    """A workspace still on Pipedream, with the network wired to explode."""
    service = IntegrationActionService()
    service._integrations = _Repo(PIPEDREAM_ROW)

    async def _never(*a, **k):
        pytest.fail("the action must not reach the vendor")

    monkeypatch.setattr(IntegrationActionService, "_get_pd_token", _never)
    monkeypatch.setattr(IntegrationActionService, "_run_pipedream_action", _never)
    return service


def _run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("spelling", ["from_address", "from_email", "from", "sender"])
def test_a_sender_is_recognised_however_it_is_spelled(spelling):
    """Call sites were written against two vendors at different times. A sender the guard
    does not recognise is a sender that silently does not happen."""
    assert _sender_in({"to": "a@b.com", spelling: "info@zavorik.com"}) == "info@zavorik.com"


def test_no_sender_named_is_not_a_sender():
    assert _sender_in({"to": "a@b.com"}) == ""
    assert _sender_in({"to": "a@b.com", "from_address": "  "}) == ""


def test_pipedream_refuses_to_send_as_an_address_it_cannot_set(pipedream):
    """Loudly, rather than from whichever address Gmail defaults to. The founder can act on
    a refusal; nobody can act on a reply that already went out looking correct."""
    out = _run(pipedream.execute("co-1", "gmail", "gmail-send-email",
                                 {"to": "priya@northwind.co.uk", "subject": "Re: x",
                                  "body": "hi", "from_address": "info@zavorik.com"}))
    assert out["success"] is False
    assert "info@zavorik.com" in out["error"]
    assert out["detail"] == "pipedream backend cannot set a From address"


def test_pipedream_still_sends_when_no_sender_was_named(monkeypatch):
    """The guard must not break every ordinary email. Only a caller that asked for a
    specific From is refused - everything else is the behaviour that already existed."""
    service = IntegrationActionService()
    service._integrations = _Repo(PIPEDREAM_ROW)
    reached: dict = {}

    async def _token(self):
        return "tok"

    async def _run_action(self, token, payload, provider, props):
        reached.update(payload)
        return {"success": True}

    monkeypatch.setattr(IntegrationActionService, "_get_pd_token", _token)
    monkeypatch.setattr(IntegrationActionService, "_run_pipedream_action", _run_action)

    out = _run(service.execute("co-1", "gmail", "gmail-send-email",
                               {"to": "priya@northwind.co.uk", "body": "hi"}))
    assert out["success"] is True
    assert reached["id"] == "gmail-send-email"


def test_the_inbound_reply_actually_names_the_address(monkeypatch):
    """Step 5 works out `reply_from` and writes it onto the email and onto the approval.
    If the send does not carry it, all of that is a stored value nothing reads - which is
    what it was."""
    import app.services.inbound_reply_service as reply_mod
    import app.services.integration_action_service as actions_mod
    from app.services.approval_service import ApprovalService

    sent: dict = {}

    class _Actions:
        async def execute(self, company_id, provider, action, props, *, account_ref=None):
            sent.update(props)
            return {"success": True}

    monkeypatch.setattr(actions_mod, "IntegrationActionService", _Actions)
    monkeypatch.setattr(reply_mod, "mark_sent", lambda *a, **k: None)

    svc = ApprovalService.__new__(ApprovalService)
    out = svc._execute_inbound_reply({
        "company_id": "co-1", "email_id": "e-1", "to": "priya@northwind.co.uk",
        "subject": "Re: Pricing", "body": "During early access it is free.",
        "reply_from": "info@zavorik.com", "reply_account_ref": "acc-1",
    })
    assert out["status"] == "sent"
    assert _sender_in(sent) == "info@zavorik.com", (
        "the reply went out without naming the address the customer wrote to")
