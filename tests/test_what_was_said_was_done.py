"""What a week of updates said against what was there (10-14 Dec, one workspace).

Three Reddit "threads" that never existed were drafted to and the step marked done; "Implemented
the CSS plan" went out on a day nothing changed; three X posts sat in a table nobody can approve,
one of them a refusal to quote a price; a step handed back once was news two mornings running;
one engine of three answered and the score read as the whole picture; the same nightly reminder
named the same five approvals, cut at 40 characters; and an audit done twice was planned again.
"""
from datetime import datetime, timedelta, timezone

import pytest


# ── 1. a thread no search returned is not a thread ──────────────────────────────

def test_made_up_thread_links_are_found_and_real_ones_pass():
    from app.agents.marketing.social.reddit import invented_threads
    seen = {"https://www.reddit.com/r/startups/comments/abc123/how_do_you_plan_content/"}
    text = ("Thread 1: https://www.reddit.com/r/Entrepreneur/comments/1a2b3c/how_to_automate/\n"
            "Thread 2: https://www.reddit.com/r/startups/comments/abc123/reworded_slug/\n"
            "Thread 3: https://reddit.com/r/Marketing/comments/zz9zz9/given_by_founder")
    given = "please answer https://www.reddit.com/r/Marketing/comments/zz9zz9/given_by_founder"
    assert invented_threads(text, seen, given) == [
        "https://www.reddit.com/r/Entrepreneur/comments/1a2b3c/how_to_automate/"]


def test_a_reply_naming_made_up_threads_is_withdrawn(monkeypatch):
    from app.agents.marketing.content_base import ContentBaseAgent
    from app.agents.marketing.social.reddit import RedditSpecialist
    monkeypatch.setattr(ContentBaseAgent, "_result", lambda self, o, a, d: {"output": o})
    agent = RedditSpecialist.__new__(RedditSpecialist)
    agent._task, agent._given = "Find three threads and draft replies", ""
    agent._search_failed = "Web search is unavailable right now"
    out = agent._result("**URL:** https://www.reddit.com/r/Startups/comments/4d5e6f/need_advice/\n"
                        "> I'm the founder of ...", [], [])
    assert "No Reddit replies this time" in out["output"] and "4d5e6f" in out["output"]
    assert "Web search is unavailable" in out["output"] and "> I'm the founder" not in out["output"]
    assert out["invented_threads"]


# ── 2. what I did is what was logged ────────────────────────────────────────────

def test_what_i_did_without_a_logged_action_is_left_out():
    from app.services.company.proactive_service import ProactiveService
    svc = ProactiveService.__new__(ProactiveService)
    digest = ("*Since yesterday*\n- The site score held at 73\n\n*What I did*\n"
              "- Implemented the CSS optimization plan, improving LCP by ~150 ms\n\n"
              "*What needs you*\n- Approve the welcome emails\n")
    out = svc._reconcile_did(digest, actions=[{"type": "memory_searched"}])
    assert "CSS" not in out and "What I did" not in out
    assert "site score" in out and "welcome emails" in out


def test_a_receipt_only_update_has_no_filler():
    from app.services.company.proactive_service import ProactiveService
    out = ProactiveService._receipt_only_digest([{"type": "research_done", "topic": "pricing pages", "sources": 2}])
    assert "safe internal action" not in out and out.startswith("*What I did*")
    assert "pricing pages" in out


# ── 3. posts wait in Approvals; a refusal is never a post ───────────────────────

@pytest.mark.parametrize("copy", [
    "I don't have a confirmed price I can quote here: I'll check and come back rather than guess. #OurCo #GrowthTeam",
    "I don’t have a confirmed price I can quote here — I’ll check and come back rather than guess.",
])
def test_the_price_refusal_is_caught_however_it_is_punctuated(copy):
    from app.agents.marketing.reply_claims import is_holding_line
    assert is_holding_line(copy)


def test_real_copy_about_prices_is_not_a_refusal():
    from app.agents.marketing.reply_claims import is_holding_line
    assert not is_holding_line("Tiny teams stall from stitching tools together. See what a confirmed plan looks like.")


def test_posts_written_with_nobody_watching_go_to_approvals():
    from app.agents.marketing.social_media_manager import SocialMediaManager
    smm = SocialMediaManager.__new__(SocialMediaManager)
    smm.ROLE, smm._intent = "social_media_manager", {"schedule": False}    # the brief asked for posts, not a schedule
    assert smm._wants_sign_off() is False
    assert smm._schedule_not_asked("submit_campaign_for_approval") is not None
    smm._hold_sends = True
    assert smm._wants_sign_off() is True
    assert smm._schedule_not_asked("submit_campaign_for_approval") is None
    assert smm._schedule_not_asked("posting_queue") is not None             # approval, never the queue


# ── 4. the morning says what is new since the last morning ──────────────────────

def test_the_briefing_leaves_out_what_the_last_one_said(monkeypatch):
    from app.services.company import team_activity as ta
    from app.services.company.briefing_service import BriefingService
    last = datetime(2026, 12, 11, 3, 49, tzinfo=timezone.utc)
    record = {"missions": [{"name": "Marketing week", "steps": [
        {"title": "Audit the pages", "owner": "Marketing", "status": "done",
         "returned": {"at": "2026-12-10T18:41:25+00:00", "when": "yesterday 00:11"}},
        {"title": "Write the X posts", "owner": "Marketing", "status": "done",
         "returned": {"at": "2026-12-11T18:46:13+00:00", "when": "today 00:16"}}]}],
        "departments": {}, "waiting_on_founder": {}}
    monkeypatch.setattr(ta, "team_activity", lambda company_id, days=2: record)
    done = BriefingService._team_since_yesterday("co", since=last)["done"]
    assert len(done) == 1 and "Write the X posts" in done[0]


def test_the_briefing_prompt_keeps_times_and_claims_no_queue():
    from app.services.company.briefing_service import BriefingService
    rules = BriefingService._BRIEFING_SYSTEM
    assert "since the last briefing" in rules and "'yesterday 00:11' is never 'today'" in rules
    assert "a draft in a file is a draft in a file" in rules


# ── 5. how many engines answered ────────────────────────────────────────────────

def _scan(engines, score=0.0):
    return {"score": score, "questions": ["q1", "q2"], "week_start": "2026-12-14", "engines": engines,
            "answers": [], "brand_rates": {}}


def test_the_report_says_how_many_engines_answered_and_does_not_compare_unlike_weeks():
    from app.services.ai_visibility import report
    now = _scan({"DeepSeek": {"answered": 9, "visible_rate": 0},
                 "Gemini": {"answered": 0, "failed": 9}, "Grok": {"answered": 0, "failed": 9}})
    before = _scan({"DeepSeek": {"answered": 9, "visible_rate": 0}, "Gemini": {"answered": 9, "visible_rate": 0},
                    "Grok": {"answered": 0, "failed": 9}})
    body = report.compose({"name": "Our Co"}, now, before)
    assert "from 1 of the 3 engines asked (DeepSeek)" in body
    assert "not compared with last week" in body and "(+0)" not in body


def test_a_week_no_engine_answered_has_no_score_and_no_crash():
    from app.services.ai_visibility import report
    body = report.compose({"name": "Our Co"}, _scan({"Gemini": {"answered": 0}}, score=None), None)
    assert "no score" in body


def test_questions_and_advice_stay_on_what_is_sold_today():
    from app.services.ai_visibility import advice, questions
    assert "coming soon" in questions._SYSTEM and "coming soon" in advice._SYSTEM


# ── 6. done work is not planned again ───────────────────────────────────────────

class _Table:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        return type("R", (), {"data": self.rows})()


def test_the_week_is_told_what_earlier_weeks_finished(monkeypatch):
    from app.db import client
    from app.services.departments import mission

    class _Repo:
        def steps_for(self, ids):
            return {"w1": [{"title": "Audit the pages for AI answers", "status": "done", "owner": "Marketing",
                            "updated_at": "2026-11-28T10:00:00+00:00"},
                           {"title": "Write the welcome emails", "status": "blocked", "owner": "Marketing"}],
                    "w2": [{"title": "Find ten companies", "status": "done", "owner": "Sales"}]}

    monkeypatch.setattr(client, "supabase", type("S", (), {"table": lambda self, n: _Table([{"id": "w1"}, {"id": "w2"}])})())
    monkeypatch.setattr("app.repositories.initiative_repository.InitiativeRepository", lambda: _Repo())
    lines = mission.done_before("co", "Marketing", skip="w0")
    assert lines == ["Done in earlier weeks:", "- Audit the pages for AI answers (done 2026-11-28)"]
    brief = mission.week_brief(ground="", worth="", waits=[("nothing", "x")], never="", max_items=3)
    assert "WORK ALREADY DONE IS NOT PLANNED AGAIN" in brief
