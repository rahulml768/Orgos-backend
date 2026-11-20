"""A scheduled post goes out at the time the founder was shown, and when it cannot, they hear
why. Measured: "asap" on the approval published at once while the planner showed tomorrow
09:00; "Monday 9am" was stored nowhere and published on approval; a bare time was read as
UTC; holding a post wiped its picture from the planner; and a failed scheduled post only
turned a row grey. Mocked: no database, no network."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.agents.marketing.social_media_manager import SocialMediaManager
from app.services.social.due_posts import DuePosts
from app.services.workflow.approval_service import ApprovalService

NEXT_SLOT = "2026-12-01T03:30:00+00:00"


@pytest.fixture
def quinn(monkeypatch):
    monkeypatch.setattr("app.agents.marketing.best_times.asap_iso", lambda cid, plat: (NEXT_SLOT, "plan"))
    monkeypatch.setattr("app.services.company.company_clock.company_timezone",
                        lambda cid, company=None: "Asia/Kolkata")
    q = SocialMediaManager.__new__(SocialMediaManager)
    q.company_id, q.node, q._task = "co", {"name": "Quinn", "role": "social_media_manager"}, ""
    return q


def _future(days=3):
    return (datetime.now(timezone.utc) + timedelta(days=days)).replace(microsecond=0)


def test_asap_is_the_next_good_slot(quinn):
    assert quinn._resolve_when("twitter", "asap") == (NEXT_SLOT, "", "")
    assert quinn._resolve_when("twitter", "") == (NEXT_SLOT, "", "")


def test_a_bare_time_is_on_the_company_clock(quinn):
    day = _future().date().isoformat()
    iso, note, err = quinn._resolve_when("twitter", f"{day}T09:00")
    assert not err and not note
    assert iso == f"{day}T03:30:00+00:00"                     # 09:00 IST, not 09:00 UTC


def test_a_time_with_a_zone_is_kept(quinn):
    when = _future()
    assert quinn._resolve_when("twitter", when.isoformat())[0] == when.isoformat()


def test_a_passed_time_moves_to_the_next_slot_and_says_so(quinn):
    iso, note, err = quinn._resolve_when("twitter", "2024-10-01T09:00")
    assert iso == NEXT_SLOT and "already passed" in note and not err


def test_words_that_are_not_a_time_are_sent_back(quinn):
    iso, _, err = quinn._resolve_when("twitter", "Monday 9am")
    assert iso == "" and "YYYY-MM-DDTHH:MM" in err


def test_scheduling_with_an_unreadable_time_queues_nothing(quinn, monkeypatch):
    monkeypatch.setattr("app.services.workflow.approval_service.ApprovalService",
                        lambda: pytest.fail("nothing to approve"))
    result, action = quinn._schedule_social_post({"platform": "twitter", "post_copy": "Rain is not a rest day.",
                                                  "scheduled_at": "Monday 9am"})
    assert action["type"] == "error" and "Nothing was queued" in result["error"]


def test_the_approval_carries_the_slot_the_planner_shows(quinn, monkeypatch):
    seen = {}
    quinn._finish_written = lambda posts, topic: {"over": [], "trimmed": [], "removed": [], "unsourced": []}
    quinn.provider_connected = lambda p: True
    quinn._auto_save = lambda *a, **k: None
    monkeypatch.setattr("app.services.scheduling.calendar_service.CalendarService",
                        lambda: SimpleNamespace(create_item=lambda cid, d: seen.update(cal=d) or {"id": "c1", **d},
                                                update_item=lambda *a, **k: {}))
    monkeypatch.setattr("app.services.workflow.approval_service.ApprovalService",
                        lambda: SimpleNamespace(request_approval=lambda **k: seen.update(appr=k) or {"id": "a1"}))
    quinn._schedule_social_post({"platform": "twitter", "post_copy": "Rain is not a rest day."})
    assert seen["cal"]["scheduled_at"] == NEXT_SLOT
    assert seen["appr"]["payload"]["scheduled_at"] == NEXT_SLOT          # never "asap"


# ── holding an approved post for its slot ────────────────────────────────────────

def _svc_with_calendar(monkeypatch, row=None, created=None):
    writes = []

    class Cal:
        def get_item(self, cid, item_id):
            return row

        def update_item(self, cid, item_id, data):
            writes.append(("update", item_id, data))
            return {"id": item_id}

        def create_item(self, cid, data):
            writes.append(("create", None, data))
            return created

    monkeypatch.setattr("app.services.scheduling.calendar_service.CalendarService", Cal)
    return ApprovalService.__new__(ApprovalService), writes


def test_holding_keeps_the_rows_picture_and_campaign(monkeypatch):
    row = {"id": "c1", "approval_id": "a1", "metadata": {"asset_id": "img1", "campaign": "Rain week"}}
    svc, writes = _svc_with_calendar(monkeypatch, row=row)
    out = svc._hold_until("co", {"calendar_item_id": "c1", "approval_id": "a1"}, _future())
    meta = writes[0][2]["metadata"]
    assert meta == {"asset_id": "img1", "campaign": "Rain week", "approved": True}
    assert out["status"] == "scheduled"


def test_a_held_post_with_no_row_gets_one_the_publisher_can_find(monkeypatch):
    svc, writes = _svc_with_calendar(monkeypatch, created={"id": "new1"})
    out = svc._hold_until("co", {"platform": "twitter", "post_copy": "Rain is not a rest day.",
                                 "approval_id": "a9"}, _future())
    assert writes[0][0] == "create" and writes[0][2]["status"] == "scheduled"
    assert ("update", "new1", {"approval_id": "a9"}) in writes
    assert out["status"] == "scheduled" and out["calendar_item_id"] == "new1"


def test_a_held_post_that_cannot_be_put_anywhere_is_not_promised_a_time(monkeypatch):
    svc, _ = _svc_with_calendar(monkeypatch, created=None)
    out = svc._hold_until("co", {"platform": "twitter", "post_copy": "x" * 20}, _future())
    assert out["status"] == "not_scheduled"


def test_the_executed_payload_knows_which_approval_it_is():
    svc = ApprovalService.__new__(ApprovalService)
    got = {}
    svc._execute_social_post = lambda p: got.update(p) or {"status": "scheduled"}
    svc._execute_approved({"id": "a7", "company_id": "co", "type": "social_post",
                           "payload": {"platform": "twitter", "post_copy": "hi"}})
    assert got["approval_id"] == "a7" and got["company_id"] == "co"


# ── a scheduled post that fails ──────────────────────────────────────────────────

def test_a_scheduled_post_that_fails_reaches_the_founder_with_the_reason(monkeypatch):
    recorded, updated = [], []
    monkeypatch.setattr("app.repositories.department_signal_repository.DepartmentSignalRepository",
                        lambda: SimpleNamespace(record=lambda r: recorded.append(r) or r))

    class Q:
        def update(self, data):
            updated.append(data)
            return self

        def eq(self, *a):
            return self

        def execute(self):
            return SimpleNamespace(data=[{}])

    monkeypatch.setattr("app.db.client.supabase", SimpleNamespace(table=lambda t: Q()))
    row = {"id": "c1", "platform": "twitter", "scheduled_at": "2026-11-23T03:30:00+00:00",
           "body": "Rain is not a rest day.", "metadata": {"asset_id": "img1"}}
    DuePosts._tell_founder("co", row, {"status": "not_published", "error": "X returned 402: credits depleted"})
    assert updated[0]["metadata"] == {"asset_id": "img1", "publish_error": "X returned 402: credits depleted"}
    sig = recorded[0]
    assert sig["decision"] == "escalate" and sig["department"] == "Marketing"
    assert "did not go out: X returned 402: credits depleted" in sig["reason"]
