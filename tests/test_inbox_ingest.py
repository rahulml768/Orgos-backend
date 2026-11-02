"""Reading the mailbox: the second door, and everything it must not touch.

Two things make this safe, and neither is obvious from the code that does the reading.

THE FIRST DOOR STAYS LOCKED. `InboundEmailService.receive` accepts a forwarded email only if
the SENDER is a member of the workspace, because the forwarding address is public and anyone
who has seen it can post to it. Inbox mail cannot pass that check - the sender is a customer,
a stranger by definition - and the tempting fix is to relax it. That would turn the
forwarding address into something a stranger can post into. So there are two doors with two
locks, and the tests below are mostly about the wall between them.

AND NOTHING ACTS ON WHAT COMES THROUGH IT. Every prompt downstream is written for a message
a human chose to forward. An inbox is the opposite population, and pointing the pipeline at
one unchanged spends a model call per newsletter and puts drafted replies to some of them in
front of the founder. So the sweeps take `source = 'forward'` and inbox rows sit there until
a filter exists - which is what this first pass is for: finding out what an inbox looks like
rather than guessing.
"""

from __future__ import annotations

import pytest

from app.services.inbox.gmail_inbox_sync import GmailInboxSync, first_address


# ── The wall between the two doors ──────────────────────────────────────────────

def test_the_forward_door_still_checks_membership():
    """The address is public - it travels in every thread a founder forwards on. Without
    this check a stranger can post a fabricated "customer email" into a workspace, and it
    would be triaged, drafted from, and eventually learned from."""
    import inspect

    from app.services.inbox.inbound_email_service import InboundEmailService

    src = inspect.getsource(InboundEmailService.receive)
    assert "_member_id" in src
    assert "raise Rejected" in src


def test_the_two_doors_share_storage_and_nothing_else():
    """Shared insert, separate admission. Two copies of the insert would drift; one shared
    admission rule would be the security hole."""
    import inspect

    from app.services.inbox import gmail_inbox_sync
    from app.services.inbox.inbound_email_service import InboundEmailService

    assert "store_message" in inspect.getsource(InboundEmailService._store)
    assert "store_message" in inspect.getsource(gmail_inbox_sync.GmailInboxSync._store_one)
    # The sync must never reach for the forward path's admission check.
    sync_src = open("app/services/inbox/gmail_inbox_sync.py", encoding="utf-8").read()
    assert "InboundEmailService" not in sync_src
    assert "_member_id" not in sync_src


def test_every_row_says_which_door_it_came_through():
    """Three doors now - forward, inbox, sent - and a row has to name the one it used.

    `source` is not a label: `_ADMISSIBLE` is an allowlist keyed on it, so a sent message
    written as 'inbox' becomes something triage will read as a customer request and the
    reply service will draft an answer to. The value therefore has to reach `store_message`
    from the caller that actually knows which folder was read, not from a constant.
    """
    import inspect

    from app.services.inbox import gmail_inbox_sync
    from app.services.inbox.inbound_email_service import InboundEmailService

    assert '"source": "forward"' in inspect.getsource(InboundEmailService._store)

    store_src = inspect.getsource(gmail_inbox_sync.GmailInboxSync._store_one)
    assert '"source": source' in store_src
    # The default keeps the inbox door behaving exactly as it did.
    assert 'source: str = "inbox"' in store_src

    # And the sent door exists, tagged as itself rather than borrowed from the inbox.
    fetch_src = inspect.getsource(gmail_inbox_sync.GmailInboxSync._fetch)
    assert 'in:sent' in fetch_src
    assert '"sent"' in fetch_src


def test_sent_mail_is_outside_everything_the_pipeline_may_act_on():
    """The one guarantee that stops the system answering its own outbound mail.

    `_ADMISSIBLE` is an allowlist, so 'sent' is excluded by construction rather than by a
    check each sweep had to remember. If it ever becomes a denylist, this fails.
    """
    from app.services.inbox.inbound_triage_service import _ADMISSIBLE

    assert "sent" not in _ADMISSIBLE
    assert "source.eq.forward" in _ADMISSIBLE
    assert "source.eq.inbox" in _ADMISSIBLE


# ── What the pipeline may act on ────────────────────────────────────────────────
#
# This was "nothing from a mailbox, ever", and the reason was sound: every sweep selects on
# "not done yet", and a mailbox is an endless supply of not-done-yet. What changed is not
# the caution but where the choosing happens - the filter and judge now sort a mailbox into
# drop / hold / surface first, and only `surface` carries a recorded claim that something is
# being asked OF THE READER. On the measured mailbox that is 11 messages out of 444.

@pytest.mark.parametrize("module,method", [
    ("app.services.inbox.inbound_triage_service", "InboundTriageService.sweep"),
    ("app.services.inbox.inbound_extract_service", "InboundExtractService.sweep"),
    ("app.services.inbox.reply_identity_service", "ReplyIdentityService.sweep"),
    ("app.services.inbox.inbound_reply_service", "InboundReplyService.sweep"),
])
def test_every_sweep_applies_the_admission_rule(module, method):
    """The one that costs money if it is wrong. A sweep that forgets this reaches every
    newsletter ever read - as a model call, and for some of them as a drafted reply waiting
    on a founder's approval."""
    import importlib
    import inspect

    cls_name, fn_name = method.split(".")
    cls = getattr(importlib.import_module(module), cls_name)
    src = inspect.getsource(getattr(cls, fn_name))
    assert "admissible(" in src, f"{method} would sweep the whole mailbox"


def test_one_answer_unblocking_others_obeys_the_same_rule():
    """The path that is easy to miss: answering the address question re-resolves everything
    that was waiting, and "everything" must not quietly widen past the rule."""
    import inspect

    from app.services.inbox.reply_identity_service import ReplyIdentityService

    assert "admissible(" in inspect.getsource(
        ReplyIdentityService._reresolve_waiting)


def test_held_and_dropped_mail_can_never_reach_the_pipeline():
    """The line the whole `hold` tier rests on.

    Holding is defended by one promise: nothing acts on held mail, so a wrong hold costs a
    delay rather than a mistake. A draft raised from a held message breaks that promise in
    the most visible way there is - an approval, in front of the founder, for a message the
    system had decided not to show them. 'not dropped' is the tempting version of this rule
    and it is the wrong one."""
    from app.services.inbox.inbound_triage_service import _ADMISSIBLE

    assert "attention.eq.surface" in _ADMISSIBLE
    for forbidden in ("attention.eq.hold", "attention.eq.drop", "attention.eq.review",
                      "attention.neq.drop", "attention.is.null"):
        assert forbidden not in _ADMISSIBLE


def test_a_merely_read_message_is_not_admissible():
    """Reading is not judging. An inbox row that no pass has ruled on has `attention` null,
    and it must reach nothing - otherwise the sync itself becomes the thing that decides
    what gets answered."""
    from app.services.inbox.inbound_triage_service import _ADMISSIBLE

    assert "source.eq.inbox" in _ADMISSIBLE
    # inbox is admitted only in the same clause that requires a surface verdict
    assert "and(source.eq.inbox,attention.eq.surface)" in _ADMISSIBLE


def test_forwarded_mail_still_needs_no_verdict():
    """A forward is a human handing one message over. That IS the judgement, and requiring
    an `attention` verdict on top of it would silently switch the forwarding flow off - it
    never gets one, because the filter only runs on mail read from a mailbox."""
    from app.services.inbox.inbound_triage_service import _ADMISSIBLE

    assert _ADMISSIBLE.startswith("source.eq.forward,")


def test_the_rule_is_named_once():
    """Five queries, one rule. The day it changes it has to change everywhere at once - a
    pipeline half-pointed at the inbox is worse than either state."""
    import inspect

    from app.services.inbox import inbound_triage_service as mod

    assert callable(mod.admissible)
    assert inspect.getsource(mod.admissible).count("_ADMISSIBLE") == 1


# ── Consent ─────────────────────────────────────────────────────────────────────

def test_nothing_is_read_until_a_workspace_says_yes(monkeypatch):
    """Composio's Gmail toolkit asks for https://mail.google.com - the whole mailbox,
    including delete - and founders granted it in order to SEND an email. Nobody reads an
    OAuth screen and concludes they agreed to have their inbox read. The scope being
    available is not the same as having been asked."""
    import app.services.inbox.gmail_inbox_sync as mod

    calls: list = []

    class _Table:
        def select(self, *a): return self
        def eq(self, *a):
            calls.append(a)
            return self
        def execute(self):
            class R: data = []
            return R()

    monkeypatch.setattr(mod.supabase, "table", lambda name: _Table())
    out = GmailInboxSync().run_for_all_companies()
    assert out["companies"] == 0
    assert ("enabled", True) in calls, "the sync must filter on consent, not read it later"


def test_a_missing_state_table_is_silent_not_an_error(monkeypatch):
    """Before migration 098 the table does not exist, which is the normal state of a
    deployment that has not run it - not something to log every half hour forever."""
    import app.services.inbox.gmail_inbox_sync as mod

    def _boom(name):
        raise RuntimeError("relation does not exist")

    monkeypatch.setattr(mod.supabase, "table", _boom)
    assert GmailInboxSync().run_for_all_companies()["companies"] == 0


# ── Reading a message ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("value,expected", [
    ("Priya Nair <priya@northwind.co.uk>", "priya@northwind.co.uk"),
    ("PRIYA@NORTHWIND.CO.UK", "priya@northwind.co.uk"),
    ("priya@northwind.co.uk, cc@x.com", "priya@northwind.co.uk"),
    ("", ""),
])
def test_the_sender_is_read_out_of_however_it_was_written(value, expected):
    assert first_address(value) == expected


def _stored(monkeypatch, msg):
    import app.services.inbox.gmail_inbox_sync as mod

    seen: dict = {}
    monkeypatch.setattr(mod, "store_message",
                        lambda company_id, fields: seen.update(fields) or {"id": "x"})
    GmailInboxSync()._store_one("co-1", {}, msg)
    return seen


MESSAGE = {
    "messageId": "gm-1", "threadId": "th-1",
    "sender": "Priya Nair <priya@northwind.co.uk>",
    "to": "agentra69@gmail.com",
    "subject": "Pricing for 12",
    "messageText": "What does it cost?",
    "labelIds": ["INBOX", "CATEGORY_UPDATES"],
    "payload": {"headers": [{"name": "Message-ID", "value": "<abc123@mail.northwind.co.uk>"}]},
}


def test_the_headers_arrive_structured_so_nothing_has_to_be_parsed(monkeypatch):
    """The quiet win of reading the mailbox. The forward path reconstructs original_from and
    original_to out of prose a mail client wrote, and gets it wrong sometimes; here they are
    fields, and `extracted_from` says so - the extract step has nothing to do and, more to
    the point, nothing to get wrong."""
    fields = _stored(monkeypatch, MESSAGE)
    assert fields["original_from"] == "priya@northwind.co.uk"
    assert fields["original_to"] == "agentra69@gmail.com"
    assert fields["extracted_from"] == "gmail"


def test_the_thread_comes_with_the_message(monkeypatch):
    """No lookup, and none to retry: replying inside the customer's conversation is free
    once mail is read this way."""
    fields = _stored(monkeypatch, MESSAGE)
    assert fields["thread_id"] == "th-1"
    assert fields["thread_lookedup"] is True


def test_the_senders_own_message_id_is_kept(monkeypatch):
    """One customer email, forwarded by the founder AND read from their mailbox, is two
    rows under Gmail's and Postmark's different ids - and two replies to one email. The RFC
    Message-ID is the same on both, because the sending server stamped it."""
    fields = _stored(monkeypatch, MESSAGE)
    assert fields["rfc_message_id"] == "abc123@mail.northwind.co.uk"


def test_a_message_with_no_id_is_not_stored(monkeypatch):
    """Without an id there is no dedupe, and no dedupe means the same message again on
    every pass, forever."""
    import app.services.inbox.gmail_inbox_sync as mod

    monkeypatch.setattr(mod, "store_message",
                        lambda *a, **k: pytest.fail("must not store an unidentified message"))
    assert GmailInboxSync()._store_one("co-1", {}, {"subject": "x"}) is False


def test_the_backfill_is_bounded(monkeypatch):
    """The first pass reads a window, not a mailbox. Nobody is waiting on an answer to
    something from March, and reading years of it costs real money to produce nothing."""
    import app.services.inbox.gmail_inbox_sync as mod

    seen: dict = {}

    class _Actions:
        async def execute(self, company_id, provider, action, props, *, account_ref=None):
            seen.update(props)
            return {"success": True, "data": {"messages": []}}

    import app.services.integrations.integration_action_service as actions_mod
    monkeypatch.setattr(actions_mod, "IntegrationActionService", _Actions)

    GmailInboxSync()._fetch("co-1", {"backfill_days": 7})
    assert "newer_than:7d" in seen["query"]
    assert seen["max_results"] == mod.PAGE_LIMIT


def test_a_label_scope_reads_only_that_label(monkeypatch):
    """A founder handing over one shelf instead of the room. Personal mail is the risk that
    makes this feature refusable, and the answer is letting them draw the line."""
    seen: dict = {}

    class _Actions:
        async def execute(self, company_id, provider, action, props, *, account_ref=None):
            seen.update(props)
            return {"success": True, "data": {"messages": []}}

    import app.services.integrations.integration_action_service as actions_mod
    monkeypatch.setattr(actions_mod, "IntegrationActionService", _Actions)

    GmailInboxSync()._fetch("co-1", {"backfill_done": True, "scope_label": "Alex"})
    assert 'label:"Alex"' in seen["query"]
    assert "in:inbox" not in seen["query"]


def test_this_pass_only_reads(monkeypatch):
    """The point of the first pass. If it ever gains a send, a triage or a draft, the
    numbers it exists to collect stop being the reason it runs."""
    src = open("app/services/inbox/gmail_inbox_sync.py", encoding="utf-8").read()
    for forbidden in ("email.send", "gmail-send-email", "InboundTriageService",
                      "InboundReplyService", "email.reply_to_thread"):
        assert forbidden not in src, f"{forbidden} has no business in the reading pass"
