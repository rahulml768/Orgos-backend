"""Three things a rehearsal of the product's plainest requests got wrong, all on one screen:

- "What is waiting for my approval?" was answered with two of five, "the only items".
- "Write one post for X" was held to ask what X is, three runs in three.
- "Put it up for my approval" came back as a draft with nothing in Approvals.

Mocked: no model, no network, no database."""

import pytest

from app.agents.ceo.agent import CeoAgent
from app.agents.intent_router import IntentRouter
from app.agents.marketing.social_media_manager import SocialMediaManager

# ── What is waiting ───────────────────────────────────────────────────────────────────────


def _approval(i, status, day):
    return {"id": f"a{i}", "title": f"Approval {i}", "status": status, "created_at": f"2030-01-{day:02d}T00:00:00Z"}


def _alex(rows):
    class Approvals:
        def get_by_company(self, company_id, status=None):
            return [r for r in rows if not status or r["status"] == status][:100]

    alex = CeoAgent.__new__(CeoAgent)
    alex.company_id, alex._approvals = "co", Approvals()
    return alex


#: Newest first, as the repository returns them: two that wait, thirty decided, three old ones that wait.
MIXED = ([_approval(i, "pending", 28) for i in range(2)]
         + [_approval(i, "expired", 20) for i in range(2, 32)]
         + [_approval(i, "pending", 2) for i in range(32, 35)])


@pytest.mark.parametrize("status", [None, "pending", "open"])
def test_everything_still_waiting_is_listed_however_old(status):
    result, action = _alex(MIXED)._get_approvals({"status": status} if status else {})
    waiting = [a["id"] for a in result["approvals"] if a["status"] == "pending"]
    assert waiting == ["a0", "a1", "a32", "a33", "a34"]
    assert result["waiting_for_decision"] == 5 and "name all 5" in result["instruction"]
    assert action["count"] == 5


def test_a_list_that_was_cut_says_so():
    result, _ = _alex(MIXED)._get_approvals({})
    assert len(result["approvals"]) == 20 and result["total"] == 35 and result["not_shown"] == 15
    assert "Never present it as all" in result["instruction"]


def test_more_waiting_than_a_page_are_all_listed():
    result, _ = _alex([_approval(i, "pending", 5) for i in range(33)])._get_approvals({})
    assert len(result["approvals"]) == 33 and "not_shown" not in result


def test_unfinished_tasks_are_not_the_ones_cut_off():
    class Tasks:
        def get_by_company(self, company_id, status=None):
            return ([{"id": f"d{i}", "title": "done", "status": "done"} for i in range(25)]
                    + [{"id": "open", "title": "still open", "status": "in_progress"}])

    alex = CeoAgent.__new__(CeoAgent)
    alex.company_id, alex._tasks = "co", Tasks()
    result, _ = alex._get_tasks({})
    assert result["tasks"][0]["id"] == "open"
    assert result["not_shown"] == 6 and "20 of 26 tasks" in result["instruction"]


# ── A platform's name is not a mystery ────────────────────────────────────────────────────


@pytest.mark.parametrize("word", ["X", "x.com", "Insta", "FB", "Threads", "TikTok"])
def test_a_platform_is_never_asked_about(word):
    d = IntentRouter()._decision_from(
        {"action": "delegate", "department": "Marketing", "role": "social_media_manager",
         "meaning": "clear", "unplaced": [word]}, ["Marketing"])
    assert d.action == "delegate"


def test_a_word_that_names_nothing_is_still_asked_about():
    d = IntentRouter()._decision_from(
        {"action": "delegate", "department": "Marketing", "role": "social_media_manager",
         "meaning": "clear", "unplaced": ["X", "zorbital"]}, ["Marketing"])
    assert d.action == "ask_meaning" and d.unplaced == ["zorbital"]


# ── "Put it up for my approval" ───────────────────────────────────────────────────────────


def _quinn(monkeypatch, intent, posts, *, raised="ap1"):
    q = SocialMediaManager.__new__(SocialMediaManager)
    q.company_id, q.node, q._task = "co", {"name": "Quinn", "department_id": "d1"}, "Why leads go cold"
    q._intent, q._posts_this_turn = intent, posts
    q._preview_this_turn = [{"platform": p["platform"], "copy": p["copy"]} for p in posts]
    q._draft_row_ids = {id(p): f"row{i}" for i, p in enumerate(posts)}
    q._finish_written = lambda checked, topic: {"over": []}
    q._what_changed = lambda notes: ""
    q._resolve_when = lambda platform, raw: ("2030-01-07T09:00:00+00:00", "", "")
    q._when_local = lambda iso: "Monday at 9:00"
    q.provider_connected = lambda platform: True
    q._auto_save = lambda *a, **k: None
    log = {"created": [], "updated": [], "approvals": []}

    class Calendar:
        def create_item(self, company_id, data):
            log["created"].append(data)
            return {"id": f"new{len(log['created'])}", "metadata": data.get("metadata")}

        def update_item(self, company_id, item_id, data):
            log["updated"].append((item_id, data))
            return {"id": item_id, "metadata": data.get("metadata")}

    class Approvals:
        def request_approval(self, **k):
            log["approvals"].append(k)
            return {"id": raised} if raised else None

    monkeypatch.setattr("app.services.scheduling.calendar_service.CalendarService", Calendar)
    monkeypatch.setattr("app.services.workflow.approval_service.ApprovalService", Approvals)
    return q, log


ONE = [{"platform": "twitter", "copy": "A lead that waits a day has already asked someone else."}]
ASKED = {"schedule": False, "sign_off": True, "post": True}


def test_a_post_asked_for_approval_is_waiting_in_approvals(monkeypatch):
    q, log = _quinn(monkeypatch, ASKED, [dict(p) for p in ONE])
    actions = []
    out = q._leave_for_sign_off("**X post**", actions)
    assert [a["type"] for a in log["approvals"]] == ["social_post"]
    assert log["approvals"][0]["payload"]["post_copy"] == ONE[0]["copy"]
    assert "waiting in your Approvals" in out and "Nothing goes out unless you approve" in out
    assert actions[0]["type"] == "schedule_social_post"


def test_the_draft_already_stored_is_the_one_queued(monkeypatch):
    q, log = _quinn(monkeypatch, ASKED, [dict(p) for p in ONE])
    q._leave_for_sign_off("", [])
    assert log["created"] == [] and {i for i, _ in log["updated"]} == {"row0"}
    assert all("title" not in fields for _, fields in log["updated"])   # the topic stays its title


def test_several_posts_are_one_approval(monkeypatch):
    posts = [dict(ONE[0]), {"platform": "linkedin", "copy": "Follow up the same day, or someone else will."}]
    q, log = _quinn(monkeypatch, ASKED, posts)
    q._leave_for_sign_off("", [])
    assert [a["type"] for a in log["approvals"]] == ["social_campaign"]
    assert len(log["approvals"][0]["payload"]["posts"]) == 2 and log["created"] == []


@pytest.mark.parametrize("intent", [{"schedule": False, "sign_off": False, "post": True}, {}])
def test_a_draft_nobody_asked_to_queue_stays_a_draft(monkeypatch, intent):
    q, log = _quinn(monkeypatch, intent, [dict(p) for p in ONE])
    assert q._leave_for_sign_off("the post", []) == "the post" and log["approvals"] == []


def test_an_approval_already_raised_is_not_raised_twice(monkeypatch):
    q, log = _quinn(monkeypatch, ASKED, [dict(p) for p in ONE])
    q._schedule_social_post({"platform": "twitter", "post_copy": ONE[0]["copy"]})
    q._leave_for_sign_off("", [])
    assert len(log["approvals"]) == 1


def test_an_approval_that_could_not_be_raised_is_said(monkeypatch):
    q, _ = _quinn(monkeypatch, ASKED, [dict(p) for p in ONE], raised=None)
    assert "NOT in your approvals yet" in q._leave_for_sign_off("the post", [])


def test_asking_for_approval_does_not_open_the_planning_tools(monkeypatch):
    q, _ = _quinn(monkeypatch, ASKED, [dict(p) for p in ONE])
    assert q._schedule_not_asked("schedule_social_post") is None
    assert q._schedule_not_asked("posting_queue") is not None


def test_a_picture_that_cannot_be_attached_does_not_cost_the_approval(monkeypatch):
    q, log = _quinn(monkeypatch, ASKED, [dict(p) for p in ONE])
    q._preview_this_turn[0]["asset_id"] = "img1"
    monkeypatch.setattr("app.services.content.social_media_upload.publishable_url",
                        lambda company_id, asset_id: {"ok": False, "error": "no storage"})
    out = q._leave_for_sign_off("", [])
    assert len(log["approvals"]) == 1 and log["approvals"][0]["payload"]["asset_id"] is None
    assert "picture could not be attached" in out


# ── What the team said must be read is in the reply ───────────────────────────────────────


def test_the_line_is_handed_up_through_a_director(monkeypatch):
    from app.agents.ceo.delegation_result import _harvest_tell_founder
    q, _ = _quinn(monkeypatch, ASKED, [dict(p) for p in ONE])
    actions = []
    q._leave_for_sign_off("", actions)
    lines = _harvest_tell_founder({"actions": [], "delegations": [{"actions": actions}]})
    assert len(lines) == 1 and lines[0].startswith("This is waiting in your Approvals.")


def test_a_reply_that_left_the_line_out_gets_it_once():
    line = "This is waiting in your Approvals. Nothing goes out unless you approve."
    hand_off = [{"type": "department_delegated", "tell_founder": [line]}]
    assert CeoAgent._untold("Here is the post.", hand_off) == [line]
    assert CeoAgent._untold(f"Here is the post.\n\n**{line}**", hand_off) == []
    assert CeoAgent._untold("Here is the post.", [{"type": "department_delegated"}]) == []


def test_the_picture_bucket_is_made_when_it_is_missing(tmp_path, monkeypatch):
    import app.db.client as db
    import app.services.content.asset_generation_service as ags
    from app.services.content.social_media_upload import BUCKET, publishable_url
    img = tmp_path / "a.png"
    img.write_bytes(b"png")
    made = []

    class Bucket:
        def upload(self, key, data, options=None):
            if not made:
                raise RuntimeError("Bucket not found")

        def create_signed_url(self, key, ttl):
            return {"signedURL": "https://storage.example/a.png"}

    class Storage:
        from_ = staticmethod(lambda name: Bucket())
        list_buckets = staticmethod(lambda: [])
        create_bucket = staticmethod(lambda name, options=None: made.append((name, options)))

    class Assets:
        def get_asset(self, asset_id):
            return {"id": asset_id, "company_id": "co", "file_path": str(img)}

    monkeypatch.setattr(db, "supabase", type("Db", (), {"storage": Storage})())
    monkeypatch.setattr(ags, "AssetGenerationService", Assets)
    assert publishable_url("co", "a1")["ok"] is True
    assert made == [(BUCKET, {"public": False})]
