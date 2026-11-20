"""Copy that has ended is not handed on: a holding reply is never stored as a post, a draft or fact naming a
date that has passed is not given to writers as current, and a new post does not repeat one. Pure and
mocked: no database, no model."""

from datetime import date
from types import SimpleNamespace

import pytest

from app.services.content import ended

TODAY = date(2026, 11, 19)
HOLD = "I don't have a confirmed price I can quote here — I'll check and come back rather than guess."


@pytest.mark.parametrize("text,found", [
    ("Extra 15% off if you order by Oct 5.", ["Oct 5"]),
    ("Get extra 15% off when you check out before 5 October.", ["5 October"]),
    ("Sale ends 5th Oct, 2025.", ["5th Oct, 2025"]),
    ("Early access opens Dec 5.", []),
    ("Join us on 10 January.", []),           # no year and long past: next year's
    ("Free Sunday delivery on every order.", []),
    ("Launched in 2024 for teams of 5.", []),
])
def test_a_date_that_has_passed_is_found_as_written(text, found):
    assert ended.passed_dates(text, TODAY) == found


def test_only_what_names_a_passed_date_is_taken_out():
    post = "Dry, fast miles all winter. Free Sunday delivery. Extra 15% off if you order by Oct 5. #Running"
    assert ended.without_ended(post, TODAY) == "Dry, fast miles all winter. Free Sunday delivery. #Running"
    sheet = "- Sells shoes and clothing.\n- Get extra 15% off when you check out before 5 October.\n- Ships across India."
    assert ended.current_lines(sheet, TODAY) == "- Sells shoes and clothing.\n- Ships across India."
    assert ended.is_refusal(HOLD) and not ended.is_refusal("Dry, fast miles all winter.")


def test_a_holding_reply_is_never_stored_as_a_post():
    from app.repositories.calendar_repository import CalendarRepository
    inserted = []
    repo = CalendarRepository.__new__(CalendarRepository)
    repo._table = "marketing_calendar_items"
    repo._db = SimpleNamespace(table=lambda name: SimpleNamespace(
        insert=lambda rec: inserted.append(rec) or SimpleNamespace(execute=lambda: SimpleNamespace(data=[rec]))))
    assert repo.create_item({"content_type": "social_post", "body": HOLD}) is None
    assert repo.create_item({"content_type": "meeting", "body": HOLD})        # not a post: not ours to judge
    assert repo.create_item({"content_type": "post", "body": "Dry, fast miles all winter."})
    assert [r["content_type"] for r in inserted] == ["meeting", "post"]


def test_writers_are_handed_earlier_drafts_as_copy_not_facts_and_none_that_has_ended(monkeypatch):
    from app.services.departments import marketing
    monkeypatch.setattr(ended, "_today", lambda: TODAY)
    items = [{"status": "draft", "platform": "twitter", "body": HOLD},
             {"status": "draft", "platform": "twitter", "body": "Extra 15% off if you order by Oct 5. Shop now."},
             {"status": "draft", "platform": "linkedin", "body": "Training on wet roads means cutting speed work."}]
    text = marketing.drafts_text(items)
    assert "[1] (linkedin) Training on wet roads" in text and "[2]" not in text
    assert "15% off" not in text and "confirmed price" not in text
    assert "(2 left out: an offer or date that has passed, or a reply that was not a post)" in text
    assert "They are earlier copy, not facts" in text


def test_a_drafted_set_does_not_store_a_holding_reply(monkeypatch):
    from app.agents.marketing.social_media_manager import SocialMediaManager
    rows = []
    monkeypatch.setattr("app.db.client.supabase", SimpleNamespace(table=lambda name: SimpleNamespace(
        insert=lambda rec: rows.append(rec) or SimpleNamespace(execute=lambda: SimpleNamespace(data=[{"id": "r"}])))))
    q = SocialMediaManager.__new__(SocialMediaManager)
    q.company_id, q.node = "co", {"department_id": None}
    q._handoff_assets = lambda: {}
    q._store_drafts("week", [{"platform": "x", "copy": HOLD}, {"platform": "x", "copy": "Dry, fast miles all winter."}])
    assert [r["body"] for r in rows] == ["Dry, fast miles all winter."]


def test_our_site_as_a_source_for_a_post_leaves_out_what_has_ended(monkeypatch):
    from app.agents.marketing.social_copy import SocialCopyMixin
    monkeypatch.setattr(ended, "_today", lambda: TODAY)
    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository", lambda: SimpleNamespace(
        get_company=lambda cid: {"knowledge": "- Sells shoes.\n- Get extra 15% off when you check out before 5 October."}))
    monkeypatch.setattr("app.services.content.founder_voice.as_source", lambda cid: "")
    s = SocialCopyMixin.__new__(SocialCopyMixin)
    s.company_id = "co"
    s._brand_profile_block = lambda: ""
    sources = s.claim_sources()
    assert "Sells shoes" in sources and "15% off" not in sources
