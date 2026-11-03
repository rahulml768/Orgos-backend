"""Deciding what a forwarded email is, before anything expensive reads it.

Most of what a founder forwards needs a reply. Some of it is a bounce or an out-of-office,
and putting those through a full understand-and-draft pass costs money to produce nothing.
One cheap pass decides which, and writes the answer into columns so no later step has to
form its own opinion about the same prose.

The tests that matter are not the happy path. They are:

  * a model failure must never come out looking like "there was nothing here"
  * `noise` must stay rare, because the founder ALREADY filtered by choosing to forward
  * the same email must not be paid for twice

Each of those fails silently in production: nothing errors, an email simply never becomes
anything, and the founder finds out when a customer follows up.
"""

from __future__ import annotations

import pytest

from app.services.inbox.inbound_triage_service import KINDS, InboundTriageService

ROW = {
    "id": "e-1",
    "forwarded_by": "rahul@agentra.live",
    "subject": "Fwd: Proposal",
    "raw": {"TextBody": "Hi, can you send pricing by Friday?"},
}


class _Triage(InboundTriageService):
    """The model call and the write, stubbed. What is under test is what this class DOES
    with an answer - including a missing one."""

    def __init__(self, verdict, *, save_raises=False):
        self._verdict = verdict
        self.saved: dict = {}
        self.failures: list[str] = []
        self.calls = 0
        self._save_raises = save_raises

    def _judge(self, row):
        self.calls += 1
        return self._verdict

    def _record_failure(self, email_id, why):
        self.failures.append(why)


def _patch_save(monkeypatch, service):
    """Capture the update instead of writing to Supabase."""
    import app.services.inbox.inbound_triage_service as mod

    class _Tbl:
        def update(self, fields):
            if service._save_raises:
                raise RuntimeError("db down")
            service.saved = fields
            return self

        def eq(self, *_a):
            return self

        def execute(self):
            return type("R", (), {"data": []})()

    monkeypatch.setattr(mod, "supabase", type("S", (), {"table": lambda *_a: _Tbl()})())


# ── The verdict ─────────────────────────────────────────────────────────────────

def test_a_request_is_recorded_with_what_was_asked(monkeypatch):
    s = _Triage({"kind": "request", "asks_for": "pricing", "deadline": "by Friday"})
    _patch_save(monkeypatch, s)
    out = s.triage(ROW)
    assert out["kind"] == "request"
    assert out["asks_for"] == "pricing"
    assert out["deadline"] == "by Friday"
    assert out["status"] == "triaged"


def test_the_deadline_is_kept_as_the_words_that_were_used(monkeypatch):
    """Not a date. Resolving "by Friday" needs today's date and the founder's timezone,
    and a date resolved wrongly is worse than the phrase it replaced - it reads as
    certain, and the next step will act on it."""
    s = _Triage({"kind": "request", "asks_for": "x", "deadline": "end of the month"})
    _patch_save(monkeypatch, s)
    assert s.triage(ROW)["deadline"] == "end of the month"


def test_nothing_asked_leaves_the_field_empty_rather_than_inventing_one(monkeypatch):
    s = _Triage({"kind": "fyi", "asks_for": "", "deadline": ""})
    _patch_save(monkeypatch, s)
    out = s.triage(ROW)
    assert out["asks_for"] is None and out["deadline"] is None


# ── A failure must never look like a verdict ────────────────────────────────────

def test_a_model_that_returned_nothing_leaves_the_email_untriaged(monkeypatch):
    """The one that matters. If this wrote 'noise', a customer's email lost to a timeout
    would be indistinguishable from a customer's email correctly ignored - and only one of
    those is survivable."""
    s = _Triage(None)
    _patch_save(monkeypatch, s)
    out = s.triage(ROW)
    assert out["failed"]
    assert "kind" not in s.saved
    assert s.failures


@pytest.mark.parametrize("kind", ["", "urgent", "spam", "REQUEST!!", None, "unknown"])
def test_an_unrecognised_label_is_not_rounded_to_the_nearest_one(monkeypatch, kind):
    """A model returning something off-menu is a signal that it did not understand the
    email. Mapping it onto a real kind hides that; leaving it untriaged means the sweep
    tries again and a human can see the count."""
    s = _Triage({"kind": kind, "asks_for": "x", "deadline": ""})
    _patch_save(monkeypatch, s)
    assert s.triage(ROW)["failed"]
    assert "kind" not in s.saved


def test_a_write_that_fails_is_reported_not_swallowed(monkeypatch):
    s = _Triage({"kind": "request", "asks_for": "x", "deadline": ""}, save_raises=True)
    _patch_save(monkeypatch, s)
    assert s.triage(ROW)["failed"]


# ── noise is rare here, and that is the point ───────────────────────────────────

def test_the_three_kinds_are_the_only_ones():
    assert KINDS == ("request", "fyi", "noise")


def test_the_prompt_tells_the_model_the_sorting_is_already_done():
    """An inbox filter starts from "most of this is junk". This starts from the opposite:
    something already decided this message was worth looking at. If that framing is ever
    lost, Alex begins quietly dropping exactly the things that were handed to her.

    Stated as a principle rather than as "the owner forwarded it", because there are now two
    doors and only one of them involves a forward - mail read from the mailbox gets here by
    having been judged, and telling the model it was forwarded would be a plain untruth."""
    from app.services.inbox.inbound_triage_service import _SYSTEM

    low = _SYSTEM.lower()
    assert "not filtering an inbox" in low
    assert "starting point" in low
    # Both doors named, so neither framing can be quietly dropped from the prompt.
    assert "forwarded it themselves" in low
    assert "in their mailbox" in low
    assert "not a judgement about importance" in low
    # Borderline must fall towards being seen, not towards disappearing.
    assert "choose fyi" in low


def test_a_mailbox_message_is_never_described_as_forwarded():
    """The row says which door it came through, and the prompt has to match it. Telling the
    model an email was "forwarded by" its own recipient invites it to hunt for a note from
    the owner at the top - a note nobody wrote - and read the customer's own first line as
    an instruction from the founder."""
    from app.services.inbox.inbound_triage_service import InboundTriageService

    inbox = InboundTriageService._as_prompt({
        "source": "inbox", "forwarded_by": "rahul@nucleoanalytics.com",
        "original_from": "noah@heynoah.io", "subject": "calendar",
        "attention_reason": "Noah asks Rahul to connect a calendar",
        "raw": {"TextBody": "can you connect it?"},
    })
    assert "FORWARDED BY" not in inbox
    assert "READ FROM THE MAILBOX OF" in inbox
    assert "nobody wrote to you" in inbox
    # What the earlier pass concluded travels with it, so triage is not re-deciding it.
    assert "Noah asks Rahul to connect a calendar" in inbox

    forwarded = InboundTriageService._as_prompt({
        "source": "forward", "forwarded_by": "rahul@nucleoanalytics.com",
        "subject": "Fwd: pricing", "raw": {"TextBody": "see below"},
    })
    assert "FORWARDED BY" in forwarded
    assert "READ FROM THE MAILBOX OF" not in forwarded


def test_the_prompt_forbids_inventing_a_date():
    from app.services.inbox.inbound_triage_service import _SYSTEM

    assert "do not turn it into a date" in _SYSTEM.lower()


def test_the_founders_own_note_is_treated_as_an_instruction():
    """The line a founder types above a forward ("can you reply to this?") is the clearest
    statement of what they want, and it is not part of the customer's email."""
    from app.services.inbox.inbound_triage_service import _SYSTEM

    assert "note" in _SYSTEM.lower() and "instruction" in _SYSTEM.lower()


# ── Not paying twice ────────────────────────────────────────────────────────────

def test_an_already_triaged_email_is_not_judged_again(monkeypatch):
    """Postmark retries, and the immediate trigger and the sweep can both reach the same
    row. None of that should cost a second model call."""
    import app.services.inbox.inbound_triage_service as mod

    s = _Triage({"kind": "request", "asks_for": "x", "deadline": ""})

    class _Tbl:
        def select(self, *_a): return self
        def eq(self, *_a): return self
        def limit(self, *_a): return self
        def execute(self):
            return type("R", (), {"data": [{**ROW, "kind": "request"}]})()

    monkeypatch.setattr(mod, "supabase", type("S", (), {"table": lambda *_a: _Tbl()})())
    assert s.triage_one("e-1") == {"skipped": "already triaged"}
    assert s.calls == 0


# ── Wiring ──────────────────────────────────────────────────────────────────────

def test_triage_runs_after_the_response_not_inside_it():
    """Postmark allows a webhook about ten seconds and retries anything slower. A model
    call in the request path would time out, be redelivered, and be triaged again."""
    import inspect

    from app.api.v1.inbound_email_controller import postmark_inbound

    src = inspect.getsource(postmark_inbound)
    assert "background.add_task" in src
    # The task is added AFTER the work that must not be delayed, and the response follows.
    assert src.index("background.add_task") > src.index("InboundEmailService().receive")


def test_the_immediate_trigger_is_a_plain_function():
    """Hiring measured that BackgroundTasks with nested async silently dropped work on
    some hosts. A triage that never runs looks exactly like an email nobody cared about."""
    import inspect

    from app.api.v1.inbound_email_controller import _triage_now

    assert not inspect.iscoroutinefunction(_triage_now)


def test_a_retry_does_not_get_queued_for_triage_again():
    import inspect

    from app.api.v1.inbound_email_controller import postmark_inbound

    assert 'not result.get("duplicate")' in inspect.getsource(postmark_inbound)


def test_the_sweep_is_on_the_heartbeat():
    """Without the backstop, anything the immediate pass misses sits untriaged forever and
    looks identical to mail nobody sent."""
    src = open("app/main.py", encoding="utf-8").read()
    assert "inbound_triage" in src
    assert '"sweep"' in src
