"""Four ways an unprompted digest reached nobody and said nothing about it.

Every bug here produced silence, not an error, which is why all four survived in a running
product for weeks:

  * The weekly review was delivered with no `kind`, so it was stored as a DAILY briefing -
    standing on the dashboard as "today's briefing", and counted by exists_today(), so the
    Friday it landed was a Friday the morning briefing was skipped.
  * The proactive pass marked the day as done BEFORE checking whether the digest was
    deliverable, so a truncated or empty run spent the company's one daily attempt on a
    failure and never retried. Seven of nine workspaces had a marker every day and no
    digest.
  * The team roster's per-week marker was written with the week as `title` instead of
    `content`. MemoryRepository.save stores "{title}: {content}", so the marker read
    "2026-W33: " and never matched "2026-W33" - the roster was emailed on every tick.
  * The morning briefing was pushed to Slack and nowhere else, so a workspace with no Slack
    link received it nowhere at all - and slack_service.notify returns silently in exactly
    that case.
"""

from __future__ import annotations

import pytest
from datetime import datetime, timezone

from app.services.company.proactive_service import ProactiveService, _MAX_ATTEMPTS_PER_DAY
from app.services.team_report_service import TeamReportService


@pytest.fixture(autouse=True)
def offline_delivery_dependencies(monkeypatch):
    from app.repositories import memory_repository
    from app.repositories.suggestion_repository import SuggestionRepository
    from app.services.memory.reflection_service import ReflectionService
    from app.services.company import company_clock
    from app.services.social import digest_delivery

    class Memory:
        def __init__(self):
            self.rows = []

        def save(self, cid, kind, **fields):
            row = {"company_id": cid, "memory_type": kind, **fields}
            self.rows.insert(0, row)
            return row

        def get_by_type(self, cid, kind, limit=20):
            return [r for r in self.rows if r["company_id"] == cid and r["memory_type"] == kind][:limit]

    monkeypatch.setattr(memory_repository, "MemoryRepository", Memory)
    monkeypatch.setattr(SuggestionRepository, "age_out_unanswered", lambda *_: 0)
    monkeypatch.setattr(ReflectionService, "reflect", lambda *_: None)
    monkeypatch.setattr(company_clock, "local_now", lambda *_a, **_k: datetime(2026, 9, 25, 10, tzinfo=timezone.utc))
    monkeypatch.setattr(digest_delivery, "deliver", lambda *_a, **_k: {"chat": True})
    monkeypatch.setattr(ProactiveService, "_quiet_day_note", lambda *_: "All clear today.")
    monkeypatch.setattr(ProactiveService, "_ensure_shelf_follow_through", lambda self, c, d, a: (d, a))
    monkeypatch.setattr(ProactiveService, "_ensure_one_safe_execution", lambda self, c, d, a: (d, a))


# ── A weekly review is not a daily briefing ──────────────────────────────────

def test_the_weekly_review_is_delivered_as_weekly(monkeypatch):
    """Delivered as 'daily' it suppresses the very briefing it arrived alongside."""
    seen = {}
    svc = ProactiveService()

    monkeypatch.setattr(svc, "_already_ran_this_week", lambda cid: False)
    monkeypatch.setattr(svc, "_mark_ran_week", lambda cid: None)
    monkeypatch.setattr(svc, "_review", lambda *a, **kw: (
        "*1. Company summary*\n- A real week.\n*3. Risks*\n- None new.", [{"type": "okrs_fetched"}]))
    monkeypatch.setattr(svc, "_companies", type("C", (), {
        "find_one": staticmethod(lambda **kw: {"id": "co1", "owner_id": "o1"})})())

    import app.services.social.digest_delivery as dd
    monkeypatch.setattr(dd, "deliver", lambda *a, **kw: seen.update(kw) or {})

    svc.run_weekly_for_company("co1")
    assert seen.get("kind") == "weekly", (
        f"weekly review delivered as kind={seen.get('kind')!r} - exists_today() will "
        f"count it and skip that day's morning briefing"
    )


def test_alex_update_is_kind_proactive(monkeypatch):
    """Proactive must not share kind=daily with the Morning briefing."""
    seen = {}
    svc = ProactiveService()
    import app.services.social.digest_delivery as dd
    monkeypatch.setattr(dd, "deliver", lambda *a, **kw: seen.update(kw) or {})
    monkeypatch.setattr(svc, "_memory", type("M", (), {
        "save": staticmethod(lambda *a, **k: {"id": "saved"})})())

    svc._deliver("co1", {"owner_id": "o1"}, "the digest")
    assert seen.get("kind") == "proactive"
    assert "Alex's update" in (seen.get("subject") or "")


# ── A failed pass is retried, but not forever ────────────────────────────────

@pytest.mark.parametrize("digest,actions,label", [
    # The agent's own exhaustion phrasing - see ProactiveService._is_truncated.
    ("That took more steps than expected. Tell me to continue.", [{"type": "tasks_fetched"}], "truncated"),
    ("All set, anything else?", [], "no tool calls"),
])
def test_a_pass_that_reached_nobody_does_not_burn_the_day(monkeypatch, digest, actions, label):
    """Marked, it never retried; unmarked, the next tick gets another go."""
    svc = ProactiveService()
    marked = []
    attempts = []
    delivered = []

    # Stubbed so a test can never post a real digest to a real founder.
    import app.services.social.digest_delivery as dd
    monkeypatch.setattr(dd, "deliver", lambda *a, **kw: delivered.append(kw) or {})

    monkeypatch.setattr(svc, "_already_ran_today", lambda cid: False)
    monkeypatch.setattr(svc, "_attempts_today", lambda cid: 0)
    monkeypatch.setattr(svc, "_mark_ran", lambda cid: marked.append(cid))
    monkeypatch.setattr(svc, "_mark_attempt", lambda cid: attempts.append(cid))
    monkeypatch.setattr(svc, "_sweep_comments", staticmethod(lambda cid: {}))
    monkeypatch.setattr(svc, "_review", lambda *a, **kw: (digest, actions))
    monkeypatch.setattr(svc, "_companies", type("C", (), {
        "find_one": staticmethod(lambda **kw: {"id": "co1", "owner_id": "o1"})})())

    result = svc.run_for_company("co1")

    assert not result.get("posted")
    assert delivered == [], f"{label}: delivered a digest that should have been withheld"
    assert marked == [], f"{label}: marked the day done despite delivering nothing"
    assert attempts == ["co1"], f"{label}: the failed attempt was not counted"


def test_nothing_to_report_does_mark_the_day(monkeypatch):
    """A considered "nothing to report" IS the day's answer - re-running nine tool rounds
    every half hour to be told the same thing is pure waste."""
    svc = ProactiveService()
    marked = []

    monkeypatch.setattr(svc, "_already_ran_today", lambda cid: False)
    monkeypatch.setattr(svc, "_attempts_today", lambda cid: 0)
    monkeypatch.setattr(svc, "_mark_ran", lambda cid: marked.append(cid))
    monkeypatch.setattr(svc, "_mark_attempt", lambda cid: None)
    monkeypatch.setattr(svc, "_sweep_comments", staticmethod(lambda cid: {}))
    monkeypatch.setattr(svc, "_review", lambda *a, **kw: ("NOTHING_TO_REPORT", [{"type": "tasks_fetched"}]))
    monkeypatch.setattr(svc, "_companies", type("C", (), {
        "find_one": staticmethod(lambda **kw: {"id": "co1", "owner_id": "o1"})})())

    assert svc.run_for_company("co1").get("did_nothing")
    assert marked == ["co1"]


def test_retries_are_bounded(monkeypatch):
    """Each attempt is nine tool rounds of a real model and the heartbeat wakes 48 times a
    day. Unbounded retry would trade a silent failure for a costly one."""
    svc = ProactiveService()
    reviewed = []

    monkeypatch.setattr(svc, "_already_ran_today", lambda cid: False)
    monkeypatch.setattr(svc, "_attempts_today", lambda cid: _MAX_ATTEMPTS_PER_DAY)
    monkeypatch.setattr(svc, "_review", lambda *a, **kw: reviewed.append(1) or ("x", ["t"]))

    result = svc.run_for_company("co1")
    assert result.get("skipped")
    assert reviewed == [], "ran the model again after giving up for the day"


# ── The roster marker has to round-trip ──────────────────────────────────────

def test_the_roster_marker_reads_back_what_it_wrote(monkeypatch):
    """The bug the real store hid: save() merges a title into content as "{title}: {content}",
    so writing the week positionally stored "2026-W33: " and the read never matched."""
    store: list[dict] = []

    class _FakeMemory:
        """Replicates MemoryRepository.save's title/content merge - without it this test
        would pass against the broken code."""

        def save(self, company_id, memory_type, title=None, content="",
                 source="automatic", **kw):
            row = {"company_id": company_id, "memory_type": memory_type,
                   "content": f"{title}: {content}" if title else content}
            store.insert(0, row)
            return row

        def get_by_type(self, company_id, memory_type, limit=20):
            return [r for r in store
                    if r["company_id"] == company_id
                    and r["memory_type"] == memory_type][:limit]

    import app.repositories.memory_repository as mr
    monkeypatch.setattr(mr, "MemoryRepository", _FakeMemory)

    svc = TeamReportService()
    assert svc._already_sent_this_week("co1") is False, "nothing written yet"
    svc._mark_sent("co1")
    assert store and store[0]["content"] == svc._this_week(), (
        f"marker stored as {store[0]['content']!r}, expected {svc._this_week()!r}"
    )
    assert svc._already_sent_this_week("co1") is True, (
        "the marker it just wrote does not satisfy its own check - the roster will be "
        "emailed again on the next tick, and every tick after that"
    )


# ── The morning briefing reaches more than Slack ─────────────────────────────

def test_the_morning_briefing_goes_through_the_shared_fan_out(monkeypatch):
    """Slack-only meant a workspace with no Slack link got it nowhere, silently."""
    from app.services.company.briefing_service import BriefingService

    seen = {}
    svc = BriefingService()
    monkeypatch.setattr(svc, "_gather", lambda cid: {
        "overdue": [], "stale": [], "commitments": [], "pending_approvals": 1,
        "open_tasks": 1, "by_status": {}, "company": {"owner_id": "o1"}, "okrs": [],
        "has_content": True,
    })
    monkeypatch.setattr(svc, "_compose", lambda cid, data: "Here's where things stand.")
    monkeypatch.setattr(svc, "_briefings", type("B", (), {
        "save": staticmethod(lambda **kw: {"id": "b1"})})())

    import app.services.social.digest_delivery as dd
    monkeypatch.setattr(dd, "deliver", lambda *a, **kw: seen.update(kw) or {"slack": True})

    assert svc.generate("co1", "o1")
    assert seen.get("kind") == "daily"
    assert seen.get("save_in_app") is False, (
        "the briefing row is written by generate() itself - saving again would store it "
        "twice and the copy would re-trip exists_today()"
    )
    assert seen.get("want_thread") is True, "a briefing you cannot reply to is a dead end"
