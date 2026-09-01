"""A workspace that signed up yesterday should hear from Alex once - and only once.

The auto path returned None for any company with no tasks, approvals or overdue work,
which is every company in its first week - so the founder's first week was silence, from
the product whose promise is that somebody is minding the shop. The signals for that one
briefing already existed and were read by nobody: the signup crawl records what their own
site fails to state, and there may be a question waiting on them.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.services.company.briefing_service import BriefingService

KNOWLEDGE = (
    "From https://nucleo.com (auto-extracted):\n"
    "- The product is digital marketing and web development.\n"
    "- Pricing and plans: NOT STATED\n"
    "- Returns and refunds: NOT STATED\n"
    "- Support hours: NOT STATED\n"
)


def _svc() -> BriefingService:
    return BriefingService.__new__(BriefingService)


def _data(**over) -> dict:
    base = {
        "company": {"name": "Nucleo", "website": "https://nucleo.com",
                    "knowledge": KNOWLEDGE},
        "questions": [], "departments": [], "overdue": [], "stale": [],
        "commitments": [], "pending_approvals": 0, "open_tasks": 0,
        "okrs": [], "has_content": False,
    }
    return {**base, **over}


def _signals(svc, data, *, already_sent=False):
    with patch.object(BriefingService, "_starter_already_sent", return_value=already_sent):
        return svc._starter_signals("c1", data)


def test_the_gaps_in_their_own_site_are_the_thing_worth_saying():
    lines = _signals(_svc(), _data())
    gaps = next(l for l in lines if l.startswith("THEIR OWN SITE DOES NOT STATE"))
    assert "Pricing and plans" in gaps
    assert "Returns and refunds" in gaps
    assert "Support hours" in gaps
    # The headings, not the raw "NOT STATED" lines.
    assert "NOT STATED" not in gaps.split(" - taken from")[0]


def test_it_is_sent_once_and_then_never_again():
    assert _signals(_svc(), _data(), already_sent=True) == []


def test_a_company_we_know_nothing_about_gets_silence_not_a_welcome():
    """No crawl, no question: there is nothing to tell them, and a cheerful hello that
    says nothing teaches them to ignore the next one."""
    data = _data(company={"name": "Nucleo", "knowledge": ""})
    assert _signals(_svc(), data) == []


def test_a_question_waiting_on_them_is_reason_enough():
    data = _data(company={"name": "Nucleo", "knowledge": ""},
                 questions=[{"question": "Who are your competitors?"}])
    assert _signals(_svc(), data)


def test_the_missing_team_is_context_never_the_whole_message():
    """"No teams installed" alone is a settings screen, not a briefing."""
    data = _data(company={"name": "Nucleo", "knowledge": ""}, departments=[])
    assert _signals(_svc(), data) == []


def test_an_unreadable_marker_errs_towards_not_sending():
    svc = _svc()
    with patch("app.repositories.memory_repository.MemoryRepository",
               side_effect=RuntimeError("db down")):
        assert svc._starter_already_sent("c1") is True


# ── the summary the model is handed ───────────────────────────────────────────

def test_open_questions_reach_every_briefing_not_just_the_first():
    summary = _svc()._structured_summary(_data(
        questions=[{"question": "Who are your competitors?"}],
        overdue=[{"title": "Ship the deck", "days_overdue": 3}],
    ))
    assert "WAITING ON THEM: Who are your competitors?" in summary
    assert "OVERDUE TASKS" in summary


def test_a_waiting_question_alone_never_triggers_a_daily_briefing():
    """It rides along on a briefing that is going out anyway - it does not summon one
    every morning until they answer. That is the nagging open_questions exists to stop."""
    svc = BriefingService.__new__(BriefingService)
    svc._tasks = MagicMock()
    svc._tasks.get_overview.return_value = {}
    svc._commitments = MagicMock(); svc._commitments.get_open.return_value = []
    svc._approvals = MagicMock(); svc._approvals.count_pending.return_value = 0
    svc._companies = MagicMock(); svc._companies.get_by_id.return_value = {}
    svc._okrs = MagicMock(); svc._okrs.get_okrs.return_value = []
    with patch("app.repositories.open_question_repository.OpenQuestionRepository") as q, \
         patch("app.repositories.department_repository.DepartmentRepository"):
        q.return_value.unanswered.return_value = [{"question": "Who are your competitors?"}]
        data = svc._gather("c1")
    assert data["questions"]
    assert data["has_content"] is False
