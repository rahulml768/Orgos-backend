"""One email a morning: Alex's update and the weekly review reach the chat, the app and Slack on their own,
and the inbox inside the morning briefing's email, which the scheduler sends after them. Pure and mocked:
no database, no model, no mail."""

import inspect
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.services.company.briefing_service import BriefingService
from app.services.company.proactive_service import ProactiveService
from app.services.social import digest_delivery as dd

NOW = datetime(2026, 11, 20, 9, 30, tzinfo=timezone.utc)
UPDATE = "*What I did*\n- Created the demo page copy.\n\nContinue this: https://app.example/chat/1"
REVIEW = "*1. Company summary*\n- A steady week.\n*5. Next week's priorities*\n- Publish the page."


def briefing(rows):
    b = BriefingService.__new__(BriefingService)
    b._briefings = SimpleNamespace(list_recent=lambda cid, limit=12: rows)
    return b


def test_the_briefing_carries_todays_update_and_review_and_nothing_older(monkeypatch):
    monkeypatch.setattr("app.services.company.company_clock.local_now", lambda cid, company=None: NOW)
    rows = [{"kind": "weekly", "sent_at": "2026-11-20T09:11:00+00:00", "content": REVIEW},
            {"kind": "proactive", "sent_at": "2026-11-20T09:07:00+00:00", "content": UPDATE},
            {"kind": "proactive", "sent_at": "2026-11-19T09:07:00+00:00", "content": "*What I did*\n- Old."},
            {"kind": "meeting_prep", "sent_at": "2026-11-20T08:00:00+00:00", "content": "Prep."}]
    carried = briefing(rows)._carried_today("co", {})
    assert list(carried) == ["proactive", "weekly"]
    assert carried["proactive"] == "*What I did*\n- Created the demo page copy."     # the link is its own
    assert carried["weekly"] == REVIEW


def test_the_morning_email_carries_them_and_goes_even_on_a_quiet_morning(monkeypatch):
    b = briefing([])
    b._gather = lambda cid: {"has_content": False, "company": {"name": "Our Co"}, "pending_approvals": 0,
                             "open_tasks": 0}
    b._carried_today = lambda cid, company: {"proactive": "*What I did*\n- Created the demo page copy.",
                                             "weekly": REVIEW}
    b._compose = lambda cid, data: "*Today*\n- Nothing new on the board."
    b._briefings = SimpleNamespace(save=lambda **k: {"id": "b1", **k})
    seen = {}
    monkeypatch.setattr(dd, "deliver", lambda *a, **k: seen.update(k, body=a[2]) or {"email": True})
    assert b.generate("co", "u1")
    assert seen["body"] == "*Today*\n- Nothing new on the board."                    # the app's copy: its own
    assert seen["email_body"].startswith("*Today*") and "Created the demo page copy" in seen["email_body"]
    assert "Company summary" in seen["email_body"]
    assert seen["subject"] == "Our Co - morning briefing + weekly review"


def test_a_quiet_morning_with_nothing_to_carry_sends_nothing(monkeypatch):
    b = briefing([])
    b._gather = lambda cid: {"has_content": False, "company": {}, "pending_approvals": 0, "open_tasks": 0}
    b._carried_today = lambda cid, company: {}
    b._starter_signals = lambda cid, data: []
    monkeypatch.setattr(dd, "deliver", lambda *a, **k: pytest.fail("nothing to send"))
    assert b.generate("co", "u1") is None


@pytest.mark.parametrize("kind,briefed,mails", [
    ("proactive", False, False), ("weekly", False, False),       # carried by the briefing still to come
    ("proactive", True, True), ("weekly", True, True),            # came after it: mailed on its own
    ("meeting_prep", False, True),
])
def test_an_update_or_review_is_mailed_on_its_own_only_after_the_briefing_went(monkeypatch, kind, briefed, mails):
    monkeypatch.setattr("app.repositories.briefing_repository.BriefingRepository",
                        lambda: SimpleNamespace(exists_today=lambda cid, company=None: briefed))
    assert ProactiveService._mails_itself("co", {}, kind) is mails


def test_the_email_says_what_email_body_says_and_every_other_channel_says_the_digest(monkeypatch):
    mailed = []

    async def send(to, subject, body, **kw):
        mailed.append(body)
        return True

    monkeypatch.setattr("app.core.email.send_digest_email", send)
    monkeypatch.setattr(dd, "owner_email", lambda oid: "founder@example.com")
    monkeypatch.setattr(dd, "owner_phone", lambda oid: "")
    monkeypatch.setattr(dd, "open_chat_thread", lambda *a, **kw: "")
    monkeypatch.setattr(dd, "_to_whatsapp", lambda *a, **kw: None)
    monkeypatch.setattr(dd, "waiting_count", lambda cid: 0)
    dd.deliver("co", {"id": "co", "owner_id": "u"}, "briefing", header="h", subject="s", save_in_app=False,
               email_body="briefing\n\nupdate")
    assert mailed == ["briefing\n\nupdate"]


def test_the_scheduler_sends_the_briefing_after_the_update_and_the_review():
    import app.main as main
    source = inspect.getsource(main)
    tick = source[source.index('"proactive review"'):]
    assert tick.index('"proactive review"') < tick.index('"weekly review"') < tick.index('"daily briefing"')
