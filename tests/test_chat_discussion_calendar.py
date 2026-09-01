"""Deep unit tests for employee chat modes, status formatting, discussions, calendar."""

from __future__ import annotations

import pytest

from app.services.employee_chat_service import EmployeeChatService
from app.services.discussion_service import DiscussionService
from app.services.scheduling.calendar_service import CalendarService
from app.services.integrations import integration_gate as ig


@pytest.fixture
def emp_svc():
    return EmployeeChatService()


@pytest.fixture
def disc_svc():
    return DiscussionService()


@pytest.fixture
def cal_svc():
    return CalendarService()


# ── Employee chat message modes ───────────────────────────────────────────────

@pytest.mark.parametrize("msg,expected", [
    ("hi", "casual"),
    ("heya", "casual"),
    ("hello!", "casual"),
    ("what are you doing?", "status"),
    ("what are you dong?", "status"),
    ("status", "status"),
    ("give me a report", "status"),
    ("what's your memory on the campaign?", "status"),
    ("last work you did?", "status"),
    ("write me a blog post about AI", "work"),
    ("can you research competitors", "work"),
    ("how's it going", "chat"),
])
def test_message_mode(emp_svc, msg, expected):
    assert emp_svc._message_mode(msg) == expected


def test_format_status_reply_includes_all_sections(emp_svc):
    emp = {"name": "Blake", "role": "content_writer"}
    status = {
        "availability": "active",
        "active_workflows": [{
            "workflow": "content_calendar",
            "status": "running",
            "steps": ["draft (running): Q3 blog outline"],
        }],
        "tasks": [{"title": "LinkedIn post", "status": "in_progress"}],
        "recent_actions": [{"summary": "Published draft to approvals"}],
        "recent_memory": [{"content": "Founder prefers casual tone for LinkedIn"}],
    }
    reply = emp_svc._format_status_reply(emp, status)
    assert "Blake" in reply
    assert "Currently working on" in reply
    assert "content_calendar" in reply
    assert "Open tasks" in reply
    assert "LinkedIn post" in reply
    assert "Last work" in reply
    assert "Published draft" in reply
    assert "What I remember" in reply
    assert "casual tone" in reply


def test_format_status_reply_idle_honest(emp_svc):
    emp = {"name": "Quinn", "role": "social_manager"}
    reply = emp_svc._format_status_reply(emp, {"availability": "idle"})
    assert "free" in reply.lower() or "idle" in reply.lower()
    assert "No recent workflow" in reply


def test_casual_greeting_not_status(emp_svc):
    assert emp_svc._message_mode("heya") == "casual"
    # typo question should be status not casual
    assert emp_svc._message_mode("what are you dong?") == "status"


# ── Discussions ─────────────────────────────────────────────────────────────

def test_discussion_mentioned_names(disc_svc):
    names = disc_svc._mentioned_names("Hey @Blake and @Alex can you update @Quinn?")
    assert names == {"blake", "alex", "quinn"}


@pytest.mark.parametrize("raw,slug", [
    ("Marketing General", "marketing-general"),
    ("all-hands", "all-hands"),
    ("Sales Pipeline!!!", "sales-pipeline"),
])
def test_discussion_slugify(disc_svc, raw, slug):
    assert disc_svc._slugify(raw) == slug


# ── Calendar ─────────────────────────────────────────────────────────────────

def test_calendar_platform_normalization(cal_svc):
    assert cal_svc._norm_platform("LinkedIn") == "linkedin"
    assert cal_svc._norm_platform("email") == "email"


def test_calendar_content_type_inference(cal_svc):
    assert cal_svc._infer_content_type("email", None) == "email"
    assert cal_svc._infer_content_type("linkedin", "post") == "post"
    assert cal_svc._infer_content_type("blog", None) == "blog"


def test_calendar_parse_scheduled_iso(cal_svc):
    from datetime import datetime, timezone
    base = datetime(2026, 6, 1, tzinfo=timezone.utc)
    out = cal_svc._parse_scheduled(None, "2026-06-15", base)
    assert out is not None
    assert "2026-06-15" in out


# ── Anti-hallucination / execution grounding ──────────────────────────────────

def test_execution_confirmation_detected():
    history = "Should I launch the Meta campaign for 500 rupees?"
    assert ig.is_confirmation("yes", history)
    assert ig.is_confirmation("confirm", history)
    assert not ig.is_confirmation("yes", "hi how are you")


def test_planning_yes_is_not_launch_confirmation():
    """'yeah' after run-google-ads planning should execute work, not block launch."""
    convo = (
        "run google ads drive sales usa 500 recommend me "
        "I'll set up the campaign sound good?"
    )
    assert not ig.is_launch_confirmation("yeah", convo)
    assert not ig.is_launch_confirmation("yup", convo)


def test_employee_thread_ready_for_work():
    from app.services.employee_chat_service import EmployeeChatService

    svc = EmployeeChatService.__new__(EmployeeChatService)
    convo = "run google ads drive sales usa 500 don't ask so many questions"
    assert svc._thread_ready_for_work(convo, "yeah")
    assert svc._resolve_mode([], "yeah", convo) == "work"


def test_infer_platforms_meta_launch():
    platforms = ig.infer_required_platforms(
        "launch the meta ads campaign for OrgOS", role="meta_ads_manager",
    )
    assert "meta_ads" in platforms


def test_infer_platforms_skips_draft_only():
    assert ig.infer_required_platforms("write a blog draft about AI") == []


def test_enforce_blocks_live_claim_when_not_connected(monkeypatch):
    monkeypatch.setattr(
        "app.services.integrations.integration_gate.is_provider_connected",
        lambda *a, **k: False,
    )
    bad = "so the campaign is live now"
    fixed = ig.sanitize_execution_claim(
        bad, None, "company-1",
        "launch meta campaign confirm", "meta_ads_manager",
    )
    assert "campaign is live" not in fixed.lower()
    assert "connected" in fixed.lower()


def test_grounded_confirmation_blocks_launch_without_integration(monkeypatch):
    monkeypatch.setattr(
        "app.services.integrations.integration_gate.is_provider_connected",
        lambda *a, **k: False,
    )
    convo = "Ready to launch the campaign on Meta?"
    missing = ig.missing_for_task(None, "company-1", convo, "meta_ads_manager")
    reply = ig.confirmation_block_message(missing, "Kai")
    assert "connected" in reply.lower()


def test_enforce_allows_when_execution_proof_exists(monkeypatch):
    monkeypatch.setattr(
        "app.services.integrations.integration_gate.is_provider_connected",
        lambda *a, **k: True,
    )
    bad = "the campaign is live now"
    fixed = ig.sanitize_execution_claim(
        bad, None, "company-1", "launch meta", "meta_ads_manager", has_proof=True,
    )
    assert fixed == bad
