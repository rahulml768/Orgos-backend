from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from app.services.departments import learning
from app.services.departments.weekly import validated_weekly

NOW = datetime(2026, 10, 20, 12, tzinfo=timezone.utc)


def _lead(i, found_as, *, status="contacted", reply=None, general=True, dnc=False):
    return {"id": f"l{i}", "company_name": f"Co{i}", "status": status, "do_not_contact": dnc,
            "source_detail": f"lead list: {found_as}", "name": None if general else "Ann",
            "notes": "Address is the company's general inbox, printed on their own site" if general else "",
            "qualification": {"reply": {"stance": reply}} if reply else {}}


def _record(leads, days_old):
    receipts = [{"status": "sent", "created_at": (NOW - timedelta(days=days_old)).isoformat(),
                 "payload": {"lead_id": l["id"]}} for l in leads]
    db = MagicMock()
    db.table.return_value.select.return_value.eq.return_value.in_.return_value.execute.return_value.data = leads
    with patch("app.services.outreach.sales_delivery_service.delivery_receipts", return_value=receipts), \
         patch("app.db.client.supabase", db):
        return learning.outreach_record("co", NOW)


def test_answers_are_counted_by_kind_of_company_and_only_when_they_did_something():
    leads = ([_lead(i, "Accounting firms", reply="interested") for i in range(4)]
             + [_lead(i, "Accounting firms") for i in range(4, 9)]
             + [_lead(i, "SaaS", status="disqualified") for i in range(9, 10)]
             + [_lead(i, "SaaS") for i in range(10, 19)])
    rec = _record(leads, days_old=10)
    groups = {g["found_as"]: g for g in rec["by_kind_of_company"]}
    assert groups["Accounting firms"]["answered"] == 4 and groups["Accounting firms"]["positive"] == 4
    assert groups["SaaS"]["answered"] == 0 and groups["SaaS"]["removed"] == 1
    assert rec["answered"] == 4                      # removing a lead ourselves is not an answer
    assert groups["Accounting firms"]["enough_to_judge"] and groups["SaaS"]["enough_to_judge"]


def test_emails_in_their_first_week_are_too_early_to_judge():
    rec = _record([_lead(i, "Accounting firms") for i in range(12)], days_old=3)
    assert rec["by_kind_of_company"][0]["enough_to_judge"] is False
    assert "too early to judge" in learning.outreach_lines(rec)


def test_a_lesson_with_enough_behind_it_goes_to_the_founder_as_a_question():
    raw = {"outreach_lesson": {"answered_most": "Accounting firms 5/10", "silent_most": "SaaS 0/12",
                               "enough_to_act": True, "change_to_propose": "Focus on accounting firms"},
           "who_we_sell_to": {"says": "what_they_are"},
           "prospect": {"segment": "B2B companies", "how_many": 3}}
    out = validated_weekly(raw, 10)
    assert out["question"].startswith("Focus on accounting firms") and "5/10" in out["question"]
    assert out["prospect"]["segment"] == "B2B companies"     # this week stays on what is on file


def test_a_lesson_without_enough_behind_it_asks_nothing():
    raw = {"outreach_lesson": {"answered_most": "x", "silent_most": "y", "enough_to_act": False,
                               "change_to_propose": "Focus on x"},
           "who_we_sell_to": {"says": "what_they_are"}, "prospect": {"segment": "B2B", "how_many": 3}}
    assert validated_weekly(raw, 10)["question"] == ""
