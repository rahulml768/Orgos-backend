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

from app.services.integrations.integration_action_service import IntegrationActionService, _sender_in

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
    assert _sender_in({"to": "a@b.com", spelling: "agentra69@gmail.com"}) == "agentra69@gmail.com"


def test_no_sender_named_is_not_a_sender():
    assert _sender_in({"to": "a@b.com"}) == ""
    assert _sender_in({"to": "a@b.com", "from_address": "  "}) == ""


def test_pipedream_refuses_to_send_as_an_address_it_cannot_set(pipedream):
    """Loudly, rather than from whichever address Gmail defaults to. The founder can act on
    a refusal; nobody can act on a reply that already went out looking correct."""
    out = _run(pipedream.execute("co-1", "gmail", "gmail-send-email",
                                 {"to": "priya@northwind.co.uk", "subject": "Re: x",
                                  "body": "hi", "from_address": "agentra69@gmail.com"}))
    assert out["success"] is False
    assert "agentra69@gmail.com" in out["error"]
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


# ── Gmail's own send-as list, which was there the whole time ────────────────────

def test_the_send_as_list_is_read_rather_than_asked_for():
    """`ReplyIdentityService`'s docstring recorded the state of things: "the Gmail send-as
    list is not mapped as a capability today", so the honest fallback was to ask the
    founder. The tool exists - GMAIL_LIST_SEND_AS, verified against the live catalogue.

    A question the product can answer for itself is one it should not ask.
    """
    from app.integrations.actions import CAPABILITIES

    assert CAPABILITIES["email.list_send_as"]["composio"] == "GMAIL_LIST_SEND_AS"


def test_only_addresses_gmail_will_accept_are_recorded(monkeypatch):
    """A pending alias is one Gmail refuses at send time. Recording it turns a question the
    founder could have answered into a failure they meet after approving a reply."""
    from app.services.inbox.reply_identity_service import ReplyIdentityService

    monkeypatch.setattr(ReplyIdentityService, "_send_as_from_gmail", staticmethod(
        lambda company_id, account_ref=None: [("rahul@agentra.live", True),
                                              ("agentra69@gmail.com", False)]))
    saved: dict = {}

    class _Repo:
        def get_by_company_and_provider(self, *a):
            return {"config": {}}

        def merge_config(self, company_id, provider, patch, *, account_ref=None):
            saved.update(patch)
            return {}

    import app.repositories.integration_repository as repo_mod
    monkeypatch.setattr(repo_mod, "IntegrationRepository", _Repo)

    out = ReplyIdentityService().refresh_addresses("co-1")
    assert out == ["rahul@agentra.live", "agentra69@gmail.com"]
    assert saved["primary_address"] == "rahul@agentra.live"


def test_an_address_the_founder_named_by_hand_is_not_overwritten(monkeypatch):
    """Gmail's list does not know about a shared mailbox they forward from. Replacing the
    list with Gmail's would re-ask a question they have already answered."""
    from app.services.inbox.reply_identity_service import ReplyIdentityService

    monkeypatch.setattr(ReplyIdentityService, "_send_as_from_gmail", staticmethod(
        lambda company_id, account_ref=None: [("rahul@agentra.live", True)]))
    saved: dict = {}

    class _Repo:
        def get_by_company_and_provider(self, *a):
            return {"config": {"addresses": ["support@agentra.live"]}}

        def merge_config(self, company_id, provider, patch, *, account_ref=None):
            saved.update(patch)
            return {}

    import app.repositories.integration_repository as repo_mod
    monkeypatch.setattr(repo_mod, "IntegrationRepository", _Repo)

    ReplyIdentityService().refresh_addresses("co-1")
    assert saved["addresses"] == ["support@agentra.live", "rahul@agentra.live"]


def test_gmail_is_asked_before_the_founder_is(monkeypatch):
    """The order that makes the question rare. Only on a miss, and only once - after that
    the address is on file for every message that ever comes to it."""
    import inspect

    from app.services.inbox.reply_identity_service import ReplyIdentityService

    src = inspect.getsource(ReplyIdentityService.resolve)
    assert src.index("refresh_addresses") < src.index("self._ask("), (
        "the founder must not be asked for something Gmail was never asked for")


# ── Threading: the same problem one level up ────────────────────────────────────

def _call(payload, primary, monkeypatch):
    from app.services.workflow.approval_service import ApprovalService

    monkeypatch.setattr(ApprovalService, "_primary_address", staticmethod(lambda cid: primary))
    return ApprovalService._inbound_send_call(
        "co-1", payload, "priya@northwind.co.uk", "Re: Pricing", "It's free.",
        payload.get("reply_from", ""))


def test_a_known_thread_is_replied_into(monkeypatch):
    """A reply sent as a new message reads as somebody who never saw the original - it
    arrives under its own heading, and working out what it answers is the customer's job."""
    action, props = _call({"thread_id": "t-99", "reply_from": "rahul@agentra.live"},
                          "rahul@agentra.live", monkeypatch)
    assert action == "email.reply_to_thread"
    assert props["thread_id"] == "t-99"
    assert props["message_body"] == "It's free."


def test_the_address_beats_the_thread(monkeypatch):
    """The one real trade-off: reply_to_thread cannot set a From address and send cannot
    keep the thread. The address wins - a reply from the wrong mailbox is not recognised as
    coming from the business at all, and correct threading does not repair that. Being
    outside the thread is merely untidy."""
    action, props = _call({"thread_id": "t-99", "reply_from": "agentra69@gmail.com"},
                          "rahul@agentra.live", monkeypatch)
    assert action == "gmail-send-email"
    assert props["from_address"] == "agentra69@gmail.com"


def test_no_thread_is_a_new_message(monkeypatch):
    action, _ = _call({"reply_from": "rahul@agentra.live"}, "rahul@agentra.live", monkeypatch)
    assert action == "gmail-send-email"


def test_an_unknown_primary_never_assumes_it_matches(monkeypatch):
    """The send-as list has never been read. Empty must fail the comparison, so the reply
    goes out through the path that CAN set the address rather than the one that assumes."""
    action, _ = _call({"thread_id": "t-99", "reply_from": "rahul@agentra.live"}, "",
                      monkeypatch)
    assert action == "gmail-send-email"


def test_a_thread_is_only_matched_on_message_id():
    """Searching by sender and subject finds a thread nearly always and the RIGHT thread
    only nearly always. A reply posted into the wrong conversation is visible to the
    customer, looks deliberate, and is delivered before anyone can catch it."""
    import inspect

    from app.services.inbox.inbound_reply_service import InboundReplyService

    src = inspect.getsource(InboundReplyService._search_thread)
    assert "rfc822msgid" in src
    assert "subject" not in src.lower()


def test_a_missed_lookup_is_not_retried_forever():
    """Most forwards carry no Message-ID, so most lookups find nothing. Without recording
    the attempt that is a network call per draft, for a thread that was never there."""
    import inspect

    from app.services.inbox.inbound_reply_service import InboundReplyService

    assert "thread_lookedup" in inspect.getsource(InboundReplyService._thread_id)


def test_the_inbound_reply_actually_names_the_address(monkeypatch):
    """Step 5 works out `reply_from` and writes it onto the email and onto the approval.
    If the send does not carry it, all of that is a stored value nothing reads - which is
    what it was."""
    import app.services.inbox.inbound_reply_service as reply_mod
    import app.services.integrations.integration_action_service as actions_mod
    from app.services.workflow.approval_service import ApprovalService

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
        "reply_from": "agentra69@gmail.com", "reply_account_ref": "acc-1",
    })
    assert out["status"] == "sent"
    assert _sender_in(sent) == "agentra69@gmail.com", (
        "the reply went out without naming the address the customer wrote to")
