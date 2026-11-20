"""An unprompted digest says what is true: a weekly review that could not read where things stand is not
sent as one, "nothing needs you" is said only when nothing waits on the founder, and a morning briefing does
not repeat yesterday's lines under yesterday's times. Pure and mocked: no database, no model, no mail."""

from types import SimpleNamespace

from app.core.email import render_digest_html
from app.services.company.briefing_service import BriefingService
from app.services.company.proactive_service import ProactiveService

FAILED_REVIEW = ("I wasn't able to pull the latest task, OKR, or team-standup data needed for the weekly "
                 "review. Would you like me to retry the queries?")
REVIEW = ("*1. Company summary*\n- Two marketing deliverables landed; the demo page waits on copy.\n"
          "*2. Department reports*\n- Marketing: core documents finished.\n"
          "*5. Next week's priorities*\n- Publish the demo page.")


def test_a_weekly_review_that_could_not_read_where_things_stand_is_not_a_review():
    some_tool = [{"type": "memory_recalled"}]
    assert not ProactiveService._weekly_is_review(FAILED_REVIEW, some_tool)
    assert not ProactiveService._weekly_is_review(REVIEW, some_tool)                    # parts, no read
    assert not ProactiveService._weekly_is_review(FAILED_REVIEW, [{"type": "okrs_fetched"}])  # read, no parts
    assert ProactiveService._weekly_is_review(REVIEW, [{"type": "team_standup"}])


def test_a_weekly_review_that_is_not_one_is_not_sent(monkeypatch):
    svc = ProactiveService.__new__(ProactiveService)
    svc._already_ran_this_week = lambda cid: False
    svc._attempts_today = lambda cid, kind: 0
    svc._mark_attempt = lambda cid, kind: None
    svc._retry_pending_delivery = lambda *a, **k: None
    svc._companies = SimpleNamespace(find_one=lambda **k: {"id": "co", "name": "Our Co"})
    svc._review = lambda *a, **k: (FAILED_REVIEW, [{"type": "memory_recalled"}])
    sent = []
    svc._deliver = lambda *a, **k: sent.append(a) or True
    monkeypatch.setattr("app.services.memory.reflection_service.ReflectionService.reflect", lambda *a: None)
    monkeypatch.setattr("app.agents.ceo.agent._invalidate_snapshot", lambda *a: None)
    assert svc.run_weekly_for_company("co") == {"posted": False, "review_failed": True} and not sent


def test_nothing_needs_you_is_said_only_when_nothing_waits():
    listed = "*What I did*\n- Created the demo page copy."
    subject, html = render_digest_html("Our Co - Alex's update", listed, waiting=1)
    assert subject == "Our Co - Alex's update - 1 waiting for you"
    assert "1 thing waiting for you" in html and "Nothing needs you" not in html
    subject, html = render_digest_html("Our Co - Alex's update", listed, waiting=0)
    assert subject == "Our Co - Alex's update - nothing needs you" and "Nothing needs you right now" in html
    # Prose: nobody looked, so nothing is claimed either way.
    subject, html = render_digest_html("Our Co - your weekly review", "The week went quietly.", waiting=0)
    assert subject == "Our Co - your weekly review" and "Nothing needs you" not in html


def test_the_waiting_count_is_approvals_and_open_questions(monkeypatch):
    from app.services.social import digest_delivery

    class Query:
        def __getattr__(self, name):
            return lambda *a, **k: self

        def execute(self):
            return SimpleNamespace(data=[{"id": "a1"}, {"id": "a2"}])

    monkeypatch.setattr("app.db.client.supabase", SimpleNamespace(table=lambda name: Query()))
    monkeypatch.setattr("app.repositories.department_signal_repository.DepartmentSignalRepository",
                        lambda: SimpleNamespace(open_requests=lambda cid: [{"id": "q1"}]))
    assert digest_delivery.waiting_count("co") == 3


def test_a_briefing_drops_lines_whose_time_todays_records_do_not_have():
    today = ("TEAM SINCE YESTERDAY:\n- Marketing finished the landing page copy (today 08:40)\n"
             "WAITING: Marketing asks to connect LinkedIn")
    written = ("*Needs you*\n- Approve connecting LinkedIn.\n\n"
               "*What the teams did*\n- Completed the weekly marketing review (yesterday 21:06).\n"
               "- Returned four deliverables marked as blocked (yesterday 21:07).\n\n"
               "*Today*\n- Marketing finished the landing page copy (today 08:40).")
    out = BriefingService._without_copied_times(written, today)
    assert "yesterday 21:06" not in out and "yesterday 21:07" not in out
    assert "*What the teams did*" not in out                      # nothing left under it
    assert "- Approve connecting LinkedIn." in out and "landing page copy (today 08:40)" in out
