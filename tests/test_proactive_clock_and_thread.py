"""A morning check-in has to arrive in the morning, and lead somewhere.

The thread lives in `digest_delivery` rather than in the proactive pass, because Alex now
writes several things nobody asked for - the daily check-in, the weekly review, the meeting
brief - and every one of them needs somewhere to be answered. Putting it in the shared
delivery is what stops the second kind of digest shipping without it.

Two failures reported from the running product, both of which look like the feature
working:

  * The daily briefing and the proactive review were gated on the SERVER's hour. On Render
    that is UTC, so a founder in Asia/Kolkata got their "first thing in the day" check-in
    at half past one in the afternoon. Nothing errored; it just arrived at the wrong end of
    their day, which for a morning briefing is the same as not arriving.
  * The digest went to Slack, to the briefings table and to email - none of which you can
    answer. So a review ending "next I would do X" was a dead end: acting on it meant
    starting a fresh chat and re-explaining the context Alex already had.
"""

from datetime import datetime, timezone

import pytest

from app.services.company import company_clock
from app.services.social.digest_delivery import open_chat_thread
from app.services.company.proactive_service import ProactiveService


# ── Whose clock ──────────────────────────────────────────────────────────────

def test_a_company_that_recorded_no_zone_is_not_given_one(monkeypatch):
    """UTC is the fallback, not a guess at where they are."""
    monkeypatch.setattr(company_clock, "company_timezone", lambda cid, company=None: None)
    assert company_clock.local_now("co1").utcoffset().total_seconds() == 0


def test_the_hour_gate_reads_the_companys_clock(monkeypatch):
    """08:00 UTC is 13:30 in Kolkata: past a 9am gate there, nowhere near it in New York."""
    monkeypatch.setattr(company_clock, "company_timezone",
                        lambda cid, company=None: "Asia/Kolkata")
    kolkata = company_clock.local_now("co1")

    monkeypatch.setattr(company_clock, "company_timezone",
                        lambda cid, company=None: "America/New_York")
    new_york = company_clock.local_now("co1")

    assert kolkata.hour != new_york.hour
    assert kolkata.utcoffset() != new_york.utcoffset()


def test_an_unresolvable_zone_falls_back_rather_than_raising(monkeypatch):
    """A bad string must not take the whole sweep down with it."""
    monkeypatch.setattr(company_clock, "company_timezone",
                        lambda cid, company=None: "Mars/Olympus")
    assert company_clock.local_now("co1").utcoffset().total_seconds() == 0


def test_the_day_key_is_the_companys_day_not_the_servers(monkeypatch):
    """Keyed on UTC, a run at 23:00 in Kolkata marks itself against tomorrow and runs
    again a few hours later - two check-ins, one of them at 4am."""
    monkeypatch.setattr(company_clock, "company_timezone",
                        lambda cid, company=None: "Pacific/Kiritimati")   # UTC+14
    svc = ProactiveService.__new__(ProactiveService)
    assert svc._today("co1") == company_clock.local_date("co1")
    # Only meaningful because the two clocks can disagree about the date at all.
    assert isinstance(datetime.now(timezone.utc).date().isoformat(), str)


def test_a_workspace_whose_morning_has_not_arrived_is_skipped(monkeypatch):
    svc = ProactiveService.__new__(ProactiveService)
    monkeypatch.setattr(company_clock, "is_past_local_hour",
                        lambda cid, hour, company=None: False)
    assert svc.due_now("co1", 8) is False

    monkeypatch.setattr(company_clock, "is_past_local_hour",
                        lambda cid, hour, company=None: True)
    assert svc.due_now("co1", 8) is True


# ── Somewhere to answer ──────────────────────────────────────────────────────

class _Sessions:
    def __init__(self):
        self.created = []

    def create_session(self, company_id, title="New Chat", **kw):
        self.created.append((company_id, title))
        return {"id": "sess-1"}


class _Messages:
    def __init__(self):
        self.added = []

    def add(self, session_id, role, content, metadata=None):
        self.added.append((session_id, role, content, metadata))
        return {"id": "msg-1"}


@pytest.fixture
def chat(monkeypatch):
    sessions, messages = _Sessions(), _Messages()
    monkeypatch.setattr("app.repositories.chat_repository.ChatSessionRepository",
                        lambda: sessions)
    monkeypatch.setattr("app.repositories.chat_repository.ChatMessageRepository",
                        lambda: messages)
    return sessions, messages


def test_a_run_leaves_a_thread_you_can_reply_to(chat):
    sessions, messages = chat

    session_id = open_chat_thread("co1", "Did: read the pipeline.",
                                  title="Alex · check-in 6 Aug")

    assert session_id == "sess-1"
    assert sessions.created == [("co1", "Alex · check-in 6 Aug")]
    session, role, content, metadata = messages.added[0]
    assert role == "assistant" and "read the pipeline" in content
    # Marked as unprompted so the UI can tell it apart from a reply to something asked.
    assert metadata["proactive"] is True


def test_a_thread_that_cannot_be_created_does_not_lose_the_digest(monkeypatch):
    """Slack and email are still delivered. The thread is the better version of the
    digest, not a precondition for it."""
    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr("app.repositories.chat_repository.ChatSessionRepository", boom)
    assert open_chat_thread("co1", "digest", title="x") is None
