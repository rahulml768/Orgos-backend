"""The last step of the mailbox pipeline: surfaced mail reaching a person.

Everything before this sorts a mailbox into drop / hold / surface and stops. `surface` meant
"a script would print this if anyone ran it", and nobody runs a script every morning - so
these tests are about the two ways the delivery itself can lie:

  1. An email marked as told that was never sent. Unrecoverable and invisible: no future
     digest will mention it, and nothing records that it happened.
  2. The same email in every digest forever, which teaches the founder the list is stale.

Both are failures of WHEN the mark is written, not of what the filter decided, so that is
what is pinned here.
"""

from __future__ import annotations

import pytest

from app.services.company.proactive_service import ProactiveService


class FakeTable:
    """Enough of the query builder to record what was asked for and what was written."""

    def __init__(self, store):
        self.store = store
        self.filters = {}

    def select(self, *_a, **_k):
        return self

    def update(self, fields):
        self.store["updated"] = fields
        return self

    def eq(self, col, val):
        self.filters[col] = val
        return self

    def is_(self, col, val):
        self.filters[f"is:{col}"] = val
        return self

    def lte(self, col, val):
        self.filters[f"lte:{col}"] = val
        return self

    def or_(self, conditions):
        self.filters["or"] = conditions
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, n):
        self.filters["limit"] = n
        return self

    def execute(self):
        self.store["filters"] = dict(self.filters)
        if self.store.get("raise"):
            raise RuntimeError(self.store["raise"])
        return type("R", (), {"data": self.store.get("rows", [])})()


@pytest.fixture
def fake_db(monkeypatch):
    store = {"rows": []}
    client = type("C", (), {"table": lambda _s, _n: FakeTable(store)})()
    monkeypatch.setattr("app.db.client.supabase", client)
    return store


def surfaced(n=1, **kw):
    base = {"id": "e-1", "subject": "Re: pricing for Q3",
            "original_from": "priya@northwind.co.uk",
            "attention_reason": "client asks for confirmation",
            "attention_at": "2026-08-14T00:00:00+00:00"}
    return [{**base, "id": f"e-{i}", **kw} for i in range(n)]


SERVICE = ProactiveService()
CID = "c-1"


# ── What goes into the digest ───────────────────────────────────────────────────

def test_only_surfaced_and_only_untold_mail_is_asked_for(fake_db):
    """The conditions that make this list correct. Held mail is not shown - the whole
    defence of the `hold` tier is that nobody was shown it - and mail already told about
    must not come round again."""
    fake_db["rows"] = surfaced()
    SERVICE._inbox(CID)
    assert fake_db["filters"]["company_id"] == CID
    assert fake_db["filters"]["source"] == "inbox"
    assert fake_db["filters"]["attention"] == "surface"
    assert fake_db["filters"]["is:shown_at"] == "null"


def test_the_block_names_the_sender_and_what_they_want(fake_db):
    fake_db["rows"] = surfaced()
    out = SERVICE._inbox(CID)
    assert "priya@northwind.co.uk" in out
    assert "Re: pricing for Q3" in out
    assert "client asks for confirmation" in out


def test_the_block_says_nothing_has_been_handled_here(fake_db):
    """The model must not report a reply or action the system never performed."""
    fake_db["rows"] = surfaced()
    assert "No action or reply has been recorded" in SERVICE._inbox(CID)


def test_the_block_does_not_call_every_sender_a_customer(fake_db):
    """Surfaced mail also includes machine alerts, deadlines and decisions.

    Calling the whole list customer mail made a live digest describe exchange and bank
    notices as pending customer replies.
    """
    fake_db["rows"] = surfaced(
        original_from="noreply@service.example", subject="Capacity limit reached",
        attention_reason="service capacity needs attention")
    out = SERVICE._inbox(CID)
    assert "CUSTOMER MAIL" not in out
    assert "not necessarily customer correspondence" in out
    assert "never say a reply is pending when the item is an alert" in out


def test_an_empty_mailbox_adds_no_section(fake_db):
    """A quiet week is a real answer. An empty heading invites the model to fill it."""
    fake_db["rows"] = []
    assert SERVICE._inbox(CID) == ""


def test_a_truncated_list_says_how_many_are_left(fake_db):
    """A cap that does not announce itself is how the thirteenth customer email of a busy
    day disappears - the founder sees a full-looking list and no reason to suspect more."""
    fake_db["rows"] = surfaced(SERVICE.INBOX_IN_DIGEST + 3)
    out = SERVICE._inbox(CID)
    assert "more waiting" in out
    assert out.count("\n- ") >= SERVICE.INBOX_IN_DIGEST


def test_a_missing_column_is_silence_rather_than_a_broken_digest(fake_db):
    """Before migration 101 the column does not exist, which is the normal state of a
    deployment that has not run it. The founder's whole morning briefing must not fail over
    a section that cannot be built."""
    fake_db["raise"] = "column inbound_emails.shown_at does not exist"
    assert SERVICE._inbox(CID) == ""


# ── When the mark is written ────────────────────────────────────────────────────

def test_marking_shown_only_touches_mail_judged_before_the_cutoff(fake_db):
    """Mail that arrives DURING the run was not in the digest. Marking it would mean a
    customer email the system believes it delivered and will never mention again."""
    SERVICE._mark_inbox_shown(CID, "2026-08-14T09:00:00+00:00")
    assert fake_db["filters"]["lte:attention_at"] == "2026-08-14T09:00:00+00:00"
    assert fake_db["filters"]["is:shown_at"] == "null"
    assert fake_db["updated"]["shown_at"]


def test_marking_never_touches_held_or_dropped_mail(fake_db):
    """`hold` is defended entirely by the claim that the message was not shown. This column
    must never be able to say otherwise."""
    SERVICE._mark_inbox_shown(CID, "2026-08-14T09:00:00+00:00")
    assert fake_db["filters"]["attention"] == "surface"


def test_a_failed_mark_does_not_raise(fake_db):
    """Losing the mark repeats one digest entry tomorrow. Failing the digest over it costs
    the founder the entire briefing, so the cheaper failure is the one taken."""
    fake_db["raise"] = "connection reset"
    SERVICE._mark_inbox_shown(CID, "2026-08-14T09:00:00+00:00")


def test_the_mark_is_written_after_delivery_and_not_before():
    """The ordering this whole feature rests on. Read from the source rather than asserted
    through a full run, because what matters is that no path between composing and
    delivering can reach the mark - and a test that exercises one path proves nothing about
    the other three."""
    import inspect

    src = inspect.getsource(ProactiveService.run_for_company)
    # THE LAST delivery, not the first. A second _deliver( appeared above this one when an
    # early-exit path was added, and `index` finds that one - so the check failed while the
    # ordering it guards was still correct. What matters is that the mark comes after the
    # delivery it records, which is the last one in the method.
    assert src.rindex("self._deliver(") < src.index("self._mark_inbox_shown(")
    # Every early return - truncated, empty, nothing-to-report - sits above that delivery,
    # so none of them can reach the mark.
    assert src.index("_is_truncated") < src.rindex("self._deliver(")


def test_surfaced_mail_is_offered_to_the_review_ahead_of_the_company_s_own_state():
    """A plan or a goal reads the same tomorrow. A person waiting on an answer does not."""
    import inspect

    src = inspect.getsource(ProactiveService._signals)
    assert src.index("self._inbox(") < src.index("self._horizon(")
    assert src.index("self._inbox(") < src.index("self._measured_goals(")
