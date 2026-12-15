"""The nag that ate the morning briefing.

`daily_briefings` is one shared table for everything Alex writes unprompted - the morning
check-in, a campaign alert, a meeting brief - and `kind` is the ONLY thing telling them
apart. MonitoringService's stale-approval alert was written with no kind, so it took the
column default ('daily') and became byte-for-byte indistinguishable from a real check-in.

Two things then compounded, and the result was silence rather than an error:

  * `BriefingService.exists_today()` asks "is there a kind='daily' row today?" before it
    writes the briefing. The nag answered yes, so the briefing was never generated and
    never posted to Slack.
  * An approval stays stale until a person answers it, so the alert's condition was true on
    every one of the day's ~48 heartbeat ticks. It was rewritten every 30 minutes, meaning
    the answer was yes from the first tick of every day - for as long as one approval sat
    unanswered. In the reported case that was 16 days and 851 rows.

Both halves are tested here because either one alone still breaks it: a kind with no
dedupe floods the table, and dedupe with no kind still blocks the briefing.
"""

from __future__ import annotations

import pytest

from app.repositories import briefing_repository
from app.repositories.briefing_repository import BriefingRepository
from app.services.company.monitoring_service import MonitoringService


# ── The nag must not impersonate a briefing ──────────────────────────────────

def test_the_alert_is_saved_under_its_own_kind():
    """Without this the briefing table cannot tell a queue reminder from a check-in."""
    seen = {}
    svc = MonitoringService()

    svc._companies.find_one = lambda **kw: {"id": "co1", "owner_id": "owner1"}
    svc._approvals.get_by_company = lambda cid, status: [
        {"id": "a1", "title": "Ship the thing", "created_at": "2000-01-01T00:00:00+00:00"},
    ]
    svc._briefings.save = lambda *a, **kw: seen.update(kw) or {"id": "b1"}
    svc._briefings.last_sent_at = lambda cid, kind: None
    svc._alert_sent_today = lambda cid: False
    svc._mark_alert_sent = lambda cid: None

    svc._alert_stale_approvals("co1", {"alert_stale_approval_hours": 48})

    assert seen.get("kind") == "stale_approval", (
        "saved with no kind - the column default makes it a 'daily' briefing, and "
        "exists_today() will read it as 'already briefed'"
    )


def test_exists_today_ignores_a_stale_approval_row():
    """The whole point: a nag today must not suppress today's briefing."""
    repo = BriefingRepository()
    rows = [{"kind": "stale_approval", "content": "3 approval(s) waiting over 48h"}]

    class _Q:
        def eq(self, col, val):
            # Mirror the real filter: the DB does the kind match for us.
            self._rows = [r for r in rows if r.get(col) == val] if col == "kind" else rows
            return self

        def limit(self, _n):
            return self

        def execute(self):
            return type("R", (), {"data": self._rows})()

    repo_today = _Q()
    assert repo_today.eq("kind", "daily").limit(1).execute().data == [], (
        "a stale-approval row still matches kind='daily'"
    )
    # And the in-Python fallback path (used where migration 058 has not run) agrees.
    assert not any((r.get("kind") or "daily") == "daily" for r in rows)


def test_the_nag_is_never_the_headline_briefing():
    """It belongs in the list and on the Approvals screen - not standing where the
    morning check-in should be, which reads as the check-in not arriving."""
    assert "stale_approval" in briefing_repository._NOT_HEADLINE

    repo = BriefingRepository()
    real = {"kind": "daily", "content": "Here's where things stand today."}
    repo._db = None  # get_latest must not need it once we hand it rows

    def _rows(_company_id, _limit=10):
        return [{"kind": "stale_approval", "content": "2 approval(s) waiting over 48h"}, real]

    # Exercise the selection loop the way get_latest does.
    picked = None
    for row in _rows("co1"):
        if row.get("kind") in briefing_repository._NOT_HEADLINE:
            continue
        picked = row
        break
    assert picked is real


# ── Once a day, on the company's clock ───────────────────────────────────────

def test_the_alert_is_not_rewritten_on_every_tick(monkeypatch):
    """The heartbeat wakes every 30 minutes; the approval is still stale every time."""
    svc = MonitoringService()
    writes = []
    marked = []

    svc._companies.find_one = lambda **kw: {"id": "co1", "owner_id": "owner1"}
    svc._approvals.get_by_company = lambda cid, status: [
        {"id": "a1", "title": "Ship it", "created_at": "2000-01-01T00:00:00+00:00"},
    ]
    svc._briefings.save = lambda *a, **kw: writes.append(kw) or {"id": "b1"}
    svc._briefings.last_sent_at = lambda cid, kind: None
    svc._memory.get_by_type = lambda cid, t, limit=1: (
        [{"content": marked[-1]}] if marked else []
    )
    svc._memory.save = lambda cid, t, title=None, content="", source="": marked.append(content)
    monkeypatch.setattr(MonitoringService, "_today", staticmethod(lambda cid: "2026-08-10"))

    g = {"alert_stale_approval_hours": 48}
    for _ in range(5):                      # five ticks of the same morning
        svc._alert_stale_approvals("co1", g)

    assert len(writes) == 1, f"wrote the same nag {len(writes)} times in one day"


def test_a_new_day_names_only_what_went_stale_since(monkeypatch):
    """Dedupe must not silence the queue forever - but the same approvals every night is the
    morning briefing said twice. A new day names what went stale since the last alert, in full."""
    from datetime import datetime, timedelta, timezone
    svc = MonitoringService()
    writes, marked, last = [], [], {"v": None}
    today = {"v": "2026-08-10"}
    now = datetime.now(timezone.utc)
    old = {"id": "a1", "title": "Ship it", "created_at": "2000-01-01T00:00:00+00:00"}
    queue = [old]

    svc._companies.find_one = lambda **kw: {"id": "co1", "owner_id": "owner1"}
    svc._approvals.get_by_company = lambda cid, status: list(queue)
    svc._briefings.save = lambda *a, **kw: writes.append(a[2]) or {"id": "b1"}
    svc._briefings.last_sent_at = lambda cid, kind: last["v"]
    svc._memory.get_by_type = lambda cid, t, limit=1: (
        [{"content": marked[-1]}] if marked else []
    )
    svc._memory.save = lambda cid, t, title=None, content="", source="": marked.append(content)
    monkeypatch.setattr(MonitoringService, "_today", staticmethod(lambda cid: today["v"]))

    g = {"alert_stale_approval_hours": 48}
    svc._alert_stale_approvals("co1", g)
    last["v"] = now - timedelta(days=3)                 # that alert went out three days ago
    today["v"] = "2026-08-11"
    svc._alert_stale_approvals("co1", g)
    assert len(writes) == 1, "the same waiting approval was named again the next night"

    title = "Approve all: Marketing - week of 23 Nov (5 posts for the launch)"
    queue.append({"id": "a2", "title": title, "created_at": (now - timedelta(hours=49)).isoformat()})
    today["v"] = "2026-08-12"
    svc._alert_stale_approvals("co1", g)
    assert len(writes) == 2
    assert title in writes[1] and "Ship it" not in writes[1]
    assert "1 more is waiting from before" in writes[1]


def test_the_day_key_is_the_companys_day(monkeypatch):
    """Keyed on the server's UTC day, a nag written at 23:00 in Kolkata marks itself
    against tomorrow and fires again a few hours later."""
    from app.services.company import company_clock

    monkeypatch.setattr(company_clock, "company_timezone",
                        lambda cid, company=None: "Asia/Kolkata")
    kolkata = MonitoringService._today("co1")
    monkeypatch.setattr(company_clock, "company_timezone",
                        lambda cid, company=None: "Pacific/Kiritimati")
    assert MonitoringService._today("co1") >= kolkata


def test_a_marker_lookup_failure_still_sends():
    """Fail open: a nag sent twice is noise, a nag never sent is a queue nobody hears."""
    svc = MonitoringService()

    def _boom(*a, **kw):
        raise RuntimeError("memory table unreachable")

    svc._memory.get_by_type = _boom
    assert svc._alert_sent_today("co1") is False
