from app.services.company.briefing_service import BriefingService


def test_the_teams_record_leads_the_briefing_state_and_its_questions_come_first():
    b = BriefingService.__new__(BriefingService)
    data = {"company": {"name": "Acme"}, "okrs": [], "overdue": [], "stale": [], "commitments": [],
            "pending_approvals": 0, "open_tasks": 0, "by_status": {}, "questions": [],
            "departments": [], "meetings": [],
            "team": {"done": ["Sales emailed Co (a@co.com): 'Hi' - bounced - address does not exist"],
                     "asks": ["Sales asks: who do we go after?"], "outreach": "3 emailed, 0 answered."}}
    text = b._structured_summary(data)
    assert text.index("YOUR TEAMS ARE ASKING YOU") < text.index("WHAT THE TEAMS DID") < text.index("Company: Acme")
    assert "bounced" in text and "3 emailed" in text


def test_the_briefing_is_told_tasks_lag_the_teams_records():
    assert "lags the work" in BriefingService._BRIEFING_SYSTEM
    assert "*What the teams did*" in BriefingService._BRIEFING_SYSTEM
