"""Telling somebody you have not forgotten them.

The reply they are owed is the founder's to write. The SILENCE is not owed to anybody, and
it is the part that does the damage - a person who wrote a week ago does not know whether
their message arrived, was read, or was ignored.

NOTHING HERE SENDS. It writes the acknowledgment and raises it for a person, because the
one judgement it cannot make is whether this particular person is owed a reply at all -
one of the threads waiting in the real mailbox this was built against is a cold sales
pitch, and "apologies for the slow reply" to a vendor reads as interest.

So almost every test is about NOT raising one: to somebody already answered, on a thread
already chased, when we cannot tell which threads those are.
"""

from datetime import datetime, timedelta, timezone

from app.services.outreach.chase_service import ChaseService, acknowledgment

NOW = datetime.now(timezone.utc)


def _row(**over):
    return {"thread_id": "t1", "who": "Kailash Bisht", "address": "k@nucleo.com",
            "subject": "Scope review", "days_waiting": 7,
            "wrote_to": "work@ours.com",
            "last_message_at": (NOW - timedelta(days=7)).isoformat(), **over}


class _Waiting:
    def __init__(self, rows):
        self.rows = rows

    def waiting(self, company_id, min_days=2, limit=12):
        return list(self.rows)


def _svc(monkeypatch, rows, *, autosend=True, marked=(), replied_at=None,
         mailbox_ok=True, send_ok=True):
    """A ChaseService with the mailbox, the markers and the approval layer stubbed."""
    svc = ChaseService.__new__(ChaseService)
    svc._waiting = _Waiting(rows)
    svc.sent, svc.marks = [], []

    svc._sender = lambda cid, wrote_to: (
        {"account_ref": wrote_to, "address": wrote_to}
        if autosend and wrote_to else {})
    svc._marked = lambda cid: (None if marked is None else set(marked))
    svc._mark = lambda cid, key: svc.marks.append(key) or f"m-{key}"
    svc._unmark = lambda mark_id: svc.marks.remove(mark_id[2:])

    def find(company_id, provider, action_name, props, account_ref=None):
        if not mailbox_ok:
            return {"success": False, "error": "refused"}
        msgs = ([{"messageTimestamp": replied_at.isoformat()}] if replied_at else [])
        return {"success": True, "data": {"messages": msgs}}

    import app.core.container as container_mod

    class Actions:
        async def execute(self, **kw):
            return find(kw.get("company_id"), kw.get("provider"), kw.get("action_name"),
                        kw.get("props"), kw.get("account_ref"))

    monkeypatch.setattr(container_mod.container, "integration_action", Actions(),
                        raising=False)
    import app.services.workflow.approval_service as appr_mod

    class Approvals:
        def request_approval(self, company_id, *, title, type, payload, **kw):
            if not send_ok:
                raise RuntimeError("approvals down")
            svc.sent.append({"type": type, "title": title, "payload": payload, **kw})
            return {"id": "a1"}

    monkeypatch.setattr(appr_mod, "ApprovalService", Approvals)
    return svc


# ── The message itself ───────────────────────────────────────────────────────

def test_it_promises_nothing():
    """A date here is a commitment the founder never made, to a deadline nobody chose."""
    text = acknowledgment("Kailash Bisht")

    assert "Hi Kailash," in text
    for word in ("Monday", "Tuesday", "Friday", "tomorrow", "by ", "within"):
        assert word not in text
    assert "shortly" in text


def test_it_claims_nothing_about_the_answer():
    text = acknowledgment("Sam")
    for claim in ("looked at", "reviewed", "we have decided", "the answer"):
        assert claim not in text.lower()


def test_no_name_still_greets():
    assert acknowledgment(None).startswith("Hi,")
    assert acknowledgment("k@nucleo.com").startswith("Hi,")   # an address is not a name


# ── When it goes ─────────────────────────────────────────────────────────────

def test_a_thread_gone_quiet_gets_one_acknowledgment(monkeypatch):
    svc = _svc(monkeypatch, [_row()])
    out = svc.sweep("co1")

    assert out["drafted"] == 1
    assert svc.sent[0]["type"] == "chase_ack"
    assert svc.sent[0]["payload"]["thread_id"] == "t1"
    assert svc.marks == ["t1"]


def test_it_replies_inside_their_conversation(monkeypatch):
    """A separate email apologising for a delay is a second thing to work out."""
    svc = _svc(monkeypatch, [_row()])
    svc.sweep("co1")

    assert svc.sent[0]["payload"]["thread_id"] == "t1"


def test_with_no_thread_it_still_reaches_them(monkeypatch):
    svc = _svc(monkeypatch, [_row(thread_id="")])
    svc.sweep("co1")

    assert svc.sent[0]["payload"]["thread_id"] == ""
    assert svc.sent[0]["payload"]["subject"] == "Re: Scope review"


def test_the_sending_address_is_settled_now_not_at_send_time(monkeypatch):
    svc = _svc(monkeypatch, [_row()])
    svc.sweep("co1")

    assert svc.sent[0]["payload"]["reply_account_ref"] == "work@ours.com"
    assert svc.sent[0]["payload"]["reply_from"] == "work@ours.com"


# ── When it does not ─────────────────────────────────────────────────────────

def test_no_mailbox_means_no_draft(monkeypatch):
    svc = _svc(monkeypatch, [_row()], autosend=False)
    out = svc.sweep("co1")

    assert out["drafted"] == 0 and svc.sent == []


def test_it_answers_from_the_address_they_wrote_to(monkeypatch):
    """Measured on the real mailbox: Kailash wrote to the work address while the primary
    is a personal Gmail. A reply from the primary is a stranger answering."""
    svc = _svc(monkeypatch, [_row(wrote_to="work@ours.com"),
                             _row(thread_id="t2", wrote_to="personal@ours.com")])
    svc.sweep("co1")

    assert [d["payload"]["reply_from"] for d in svc.sent] == ["work@ours.com",
                                                              "personal@ours.com"]


def test_a_thread_whose_address_we_cannot_place_is_skipped(monkeypatch):
    """No settled account means no draft - the same refusal the inbound reply makes."""
    svc = _svc(monkeypatch, [_row(wrote_to="")])
    out = svc.sweep("co1")

    assert out["drafted"] == 0 and svc.sent == []


def test_somebody_already_answered_is_not_apologised_to(monkeypatch):
    """The limit AwaitingReplyService documents: a reply sent from the Gmail app leaves
    no trace in our own record. So the mailbox itself is asked."""
    svc = _svc(monkeypatch, [_row()], replied_at=NOW - timedelta(days=1))
    out = svc.sweep("co1")

    assert out["already_answered"] == 1
    assert svc.sent == []
    assert svc.marks == ["t1"]      # settled, so it is not re-checked every tick


def test_a_reply_older_than_their_message_does_not_count(monkeypatch):
    """We wrote to them last month; they wrote a week ago. They are still waiting."""
    svc = _svc(monkeypatch, [_row()], replied_at=NOW - timedelta(days=30))
    out = svc.sweep("co1")

    assert out["drafted"] == 1


def test_an_unreadable_mailbox_stays_quiet(monkeypatch):
    """Fails closed: a courtesy nobody sends beats apologising to somebody answered
    yesterday."""
    svc = _svc(monkeypatch, [_row()], mailbox_ok=False)
    out = svc.sweep("co1")

    assert out["drafted"] == 0 and svc.sent == []


def test_a_thread_already_chased_is_left_alone(monkeypatch):
    """The first apology buys patience; the second spends it."""
    svc = _svc(monkeypatch, [_row()], marked=["t1"])
    out = svc.sweep("co1")

    assert out["drafted"] == 0 and svc.sent == []


def test_unreadable_markers_stop_everything(monkeypatch):
    """Not knowing what was already chased is not the same as nothing being chased -
    treating them the same is how a database blip apologises to everyone twice."""
    svc = _svc(monkeypatch, [_row(), _row(thread_id="t2")], marked=None)
    out = svc.sweep("co1")

    assert out["drafted"] == 0 and svc.sent == []


def test_a_draft_that_could_not_be_raised_is_not_marked_as_done(monkeypatch):
    """Otherwise the one thread that failed is the one thread never retried."""
    svc = _svc(monkeypatch, [_row()], send_ok=False)
    out = svc.sweep("co1")

    assert out["drafted"] == 0
    assert svc.marks == []


def test_a_row_with_no_address_is_skipped(monkeypatch):
    svc = _svc(monkeypatch, [_row(address="")])
    assert svc.sweep("co1")["drafted"] == 0


def test_only_a_few_go_out_at_once(monkeypatch):
    """Nine near-identical cards at once is a list somebody clears without reading."""
    from app.services.outreach.chase_service import MAX_PER_SWEEP

    rows = [_row(thread_id=f"t{i}", address=f"p{i}@x.com") for i in range(9)]
    svc = _svc(monkeypatch, rows)

    assert svc.sweep("co1")["drafted"] == MAX_PER_SWEEP


def test_it_waits_longer_than_the_dashboard_does():
    """Three days, not two: an unattended apology should not arrive while the founder was
    still reasonably going to answer today."""
    from app.services.outreach.chase_service import MIN_DAYS_WAITING

    assert MIN_DAYS_WAITING >= 3


def test_a_chase_that_cannot_be_remembered_is_not_raised(monkeypatch):
    """The memory save returns nothing instead of raising when it fails. Unchecked, one
    morning of failed saves raised the same three cards every half hour - 39 for 22 people."""
    svc = _svc(monkeypatch, [_row(), _row(thread_id="t2", address="b@x.com")])
    svc._mark = lambda cid, key: ""
    out = svc.sweep("co1")
    assert out["drafted"] == 0 and svc.sent == []


def test_the_mark_is_checked_against_what_the_memory_kept():
    from app.services.outreach.chase_service import ChaseService
    svc = ChaseService.__new__(ChaseService)
    svc._memory = type("M", (), {"save": lambda self, *a, **k: None})()
    assert svc._mark("co1", "t1") == ""
    svc._memory = type("M", (), {"save": lambda self, *a, **k: {"id": "abc"}})()
    assert svc._mark("co1", "t1") == "abc"
