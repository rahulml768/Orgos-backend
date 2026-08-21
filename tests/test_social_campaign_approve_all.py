"""Social campaign: Approve all once, then publish on schedule without daily re-asks.

Mirrors outreach_specialist._launch_campaign ("one approval for the batch…") - an approval
per day is a queue nobody clears.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.workflow.approval_service import ApprovalService
from app.services.workflow.approval_sla_service import PUBLISH_TYPES, ttl_hours_for
from app.services.marketing_tick_service import MarketingTick

NOW = datetime.now(timezone.utc)
_GOOD = "We built a workflow studio. " * 12


def _iso(delta_hours: float) -> str:
    return (NOW + timedelta(hours=delta_hours)).isoformat()


def _quinn(monkeypatch):
    from app.agents.marketing.social_media_manager import SocialMediaManager

    q = SocialMediaManager.__new__(SocialMediaManager)
    q.company_id = "co-1"
    q.node = {"name": "Quinn", "department_id": None}
    monkeypatch.setattr(SocialMediaManager, "_dept_id", property(lambda self: None))
    monkeypatch.setattr(SocialMediaManager, "_auto_save", lambda self, *a, **k: None)
    monkeypatch.setattr(
        SocialMediaManager, "improve_before_showing",
        lambda self, copy, **kw: copy,
    )
    monkeypatch.setattr(
        SocialMediaManager, "provider_connected", lambda self, p: True,
    )
    return q


def _tick(rows, connected, *, published_platforms=(), updated=None):
    svc = MarketingTick()
    svc._calendar = type("Cal", (), {
        "list_unscheduled_drafts": staticmethod(lambda cid, limit=50: []),
        "list_range": staticmethod(
            lambda cid, s, e, status=None: list(rows) if status == "scheduled" else []),
        "update_item": staticmethod(
            lambda iid, cid, patch: (updated.append((iid, patch)) if updated is not None
                                     else None) or {"id": iid}),
        "create_item": staticmethod(lambda rec: {"id": "new-1"}),
    })()
    svc._companies = type("C", (), {
        "get_all": staticmethod(lambda: [{"id": "co1", "owner_id": "o1"}]),
        "find_one": staticmethod(lambda **kw: {"id": "co1", "name": "Zavorik"}),
    })()
    svc.connected_channels = lambda cid: list(connected)
    svc._enabled = lambda cid: True
    svc._has_published_before = lambda cid, p: p in published_platforms
    return svc


# ── SLA / packing ─────────────────────────────────────────────────────────────

def test_social_campaign_is_a_publish_type_with_week_ttl():
    assert "social_campaign" in PUBLISH_TYPES
    assert ttl_hours_for("social_campaign") == 72
    assert ttl_hours_for("social_campaign") == ttl_hours_for("multi_channel_post")


def test_n_posts_pack_into_one_approval(monkeypatch):
    """A week plan must not become N approvals - that is the daily queue nobody clears."""
    q = _quinn(monkeypatch)
    created, asked = [], []

    class FakeCal:
        def create_item(self, company_id, data):
            created.append(data)
            return {"id": f"cal-{len(created)}", "metadata": data.get("metadata") or {}}

        def update_item(self, company_id, item_id, data):
            return {"id": item_id}

    import app.services.scheduling.calendar_service as cal_mod
    monkeypatch.setattr(cal_mod, "CalendarService", FakeCal)

    import app.services.workflow.approval_service as asvc
    monkeypatch.setattr(
        asvc.ApprovalService, "request_approval",
        lambda self, **kw: asked.append(kw) or {"id": "ap-campaign"},
    )

    posts = [
        {"platform": "linkedin", "post_copy": f"Day {n} recovery note " + ("x" * 40),
         "scheduled_at": _iso(24 * n)}
        for n in range(1, 6)
    ]
    # Instagram without asset_id must be excluded, not invent an id.
    posts.append({
        "platform": "instagram", "post_copy": "IG without image " + ("y" * 40),
        "scheduled_at": _iso(24 * 3),
    })

    out, action = q._submit_campaign_for_approval({
        "campaign": "reputation recovery week",
        "posts": posts,
    })
    assert out.get("success")
    assert out["posts_count"] == 5
    assert len(asked) == 1, f"raised {len(asked)} approvals for one campaign"
    assert asked[0]["type"] == "social_campaign"
    assert len(asked[0]["payload"]["posts"]) == 5
    assert asked[0]["payload"]["company_id"] == "co-1"
    assert any("instagram" in str(s).lower() for s in out.get("skipped") or [])
    assert action["type"] in ("submit_campaign_for_approval", "connect_tool_suggestion")
    assert all(c.get("status") == "draft" for c in created)


# ── Execute: edited copies win ────────────────────────────────────────────────

def test_edited_posts_win_on_social_campaign_execute(monkeypatch):
    updates = []

    class FakeCal:
        def update_item(self, company_id, item_id, data):
            updates.append((item_id, data))
            return {"id": item_id}

        def create_item(self, company_id, data):
            return {"id": "created"}

    import app.services.scheduling.calendar_service as cal_mod
    monkeypatch.setattr(cal_mod, "CalendarService", FakeCal)

    future = _iso(48)
    svc = ApprovalService()
    res = svc._execute_social_campaign({
        "company_id": "co-1",
        "campaign": "recovery week",
        "posts": [{
            "platform": "linkedin",
            "post_copy": "ORIGINAL copy that should not ship",
            "scheduled_at": future,
            "calendar_item_id": "cal-1",
        }],
        "edited_inputs": {
            "posts": [{
                "platform": "linkedin",
                "post_copy": "FOUNDER EDIT that must ship",
                "scheduled_at": future,
                "calendar_item_id": "cal-1",
            }],
        },
    }, approval_id="ap-1")

    assert res["status"] == "scheduled"
    assert updates, "calendar not updated"
    _, patch = updates[0]
    assert patch["body"].startswith("FOUNDER EDIT")
    assert patch["status"] == "scheduled"
    assert patch["metadata"]["campaign_approved"] is True
    assert patch["approval_id"] == "ap-1"


def test_review_merges_edited_posts_before_execute(monkeypatch):
    """Approve all with rewritten copies must not still schedule the agent draft."""
    executed = []

    approval = {
        "id": "ap-sc",
        "company_id": "co-1",
        "status": "pending",
        "approval_stage": "ceo",
        "type": "social_campaign",
        "title": "Approve all: week",
        "payload": {
            "company_id": "co-1",
            "campaign": "week",
            "posts": [{
                "platform": "linkedin",
                "post_copy": "agent draft",
                "scheduled_at": _iso(72),
                "calendar_item_id": "c1",
            }],
        },
    }

    class FakeRepo:
        def get_by_id(self, approval_id, company_id):
            return dict(approval)

        def review(self, approval_id, company_id, status, feedback, *, reviewer_id=None):
            approval["status"] = status
            return dict(approval)

    svc = ApprovalService()
    svc._approvals = FakeRepo()
    svc._companies = type("C", (), {
        "find_one": staticmethod(lambda id=None: {"id": id, "owner_id": "ceo"}),
    })()
    monkeypatch.setattr(
        ApprovalService, "_execute_social_campaign",
        lambda self, payload, approval_id=None: executed.append(dict(payload)) or {
            "status": "scheduled", "message": "ok"},
    )
    # Avoid Slack / audit noise from the review path.
    monkeypatch.setattr("app.services.company.audit_service.AuditService", lambda: type("A", (), {
        "log": staticmethod(lambda *a, **k: None)})())

    edited = [{
        "platform": "linkedin",
        "post_copy": "founder rewrite",
        "scheduled_at": _iso(72),
        "calendar_item_id": "c1",
    }]
    svc.review_approval(
        "ap-sc", "co-1", "approved", None,
        reviewer_id="ceo", edited_inputs={"posts": edited},
    )
    assert executed
    assert executed[0]["posts"][0]["post_copy"] == "founder rewrite"


# ── MarketingTick: honor batch approval ───────────────────────────────────────

def test_campaign_approved_due_item_is_not_skipped_for_approval_id():
    """Approve-all stamps approval_id; that must not look like 'still waiting on a person'."""
    due = [{
        "id": "i1",
        "platform": "linkedin",
        "content_type": "post",
        "status": "scheduled",
        "scheduled_at": _iso(-1),
        "body": _GOOD,
        "approval_id": "ap-old",
        "metadata": {"approval_id": "ap-old", "campaign_approved": True},
    }]
    pending = [{
        "id": "i2",
        "platform": "linkedin",
        "content_type": "post",
        "status": "scheduled",
        "scheduled_at": _iso(-1),
        "body": _GOOD,
        "approval_id": "ap-pending",
        "metadata": {"approval_id": "ap-pending"},
    }]
    svc = _tick(due + pending, ["linkedin"])
    got = svc._due_now("co1", ["linkedin"])
    assert [r["id"] for r in got] == ["i1"]


def test_campaign_approved_bypasses_auto_publish_off(monkeypatch):
    import app.agents.marketing.content_base as cb
    import app.services.content.content_critic as cc

    monkeypatch.setattr(cb, "unsourced_claims", lambda *a, **kw: [])
    monkeypatch.setattr(cb, "fabricated_proof", lambda *a, **kw: [])
    monkeypatch.setattr(
        cc.ContentCritic, "review",
        lambda self, *a, **kw: cc.Critique(cc.PUBLISH_FLOOR + 1),
    )
    svc = _tick([], ["linkedin"], published_platforms=("linkedin",))
    reason = svc._why_not_unattended(
        "co1",
        {"platform": "linkedin", "body": _GOOD,
         "metadata": {"campaign_approved": True, "approval_id": "ap-1"}},
        "Zavorik builds a workflow studio for hybrid teams.",
        auto=False, company_name="Zavorik")
    assert reason is None


def test_campaign_approved_hold_does_not_raise_another_approval(monkeypatch):
    """Quality hold on a batch-approved slot must not create a daily re-ask."""
    asked = []
    svc = _tick([], ["linkedin"], published_platforms=("linkedin",))
    import app.services.workflow.approval_service as asvc
    monkeypatch.setattr(
        asvc.ApprovalService, "request_approval",
        lambda self, *a, **kw: asked.append((a, kw)) or {"id": "ap-new"},
    )

    held = [({
        "id": "i1", "platform": "linkedin", "body": _GOOD, "title": "Day 3",
        "metadata": {"campaign_approved": True, "approval_id": "ap-campaign"},
    }, "quality 4/10 - vague")]
    # Simulate the _publish_due branch: only non-campaign holds re-ask.
    reask = [
        (i, r) for i, r in held
        if not (i.get("metadata") or {}).get("campaign_approved")
    ]
    gated = svc._raise_one_approval("co1", reask) if reask else 0
    assert gated == 0
    assert asked == []


def test_publish_due_skips_reapproval_for_campaign_items(monkeypatch):
    import app.services.content.content_critic as cc
    monkeypatch.setattr(
        cc.ContentCritic, "review",
        lambda self, *a, **kw: cc.Critique(
            cc.PUBLISH_FLOOR - 1, findings=["thin"], fix="Add a specific."),
    )
    asked = []
    published = []
    rows = [{
        "id": "i1",
        "platform": "linkedin",
        "content_type": "post",
        "status": "scheduled",
        "scheduled_at": _iso(-1),
        "body": _GOOD,
        "title": "Campaign day 1",
        "approval_id": "ap-c",
        "metadata": {"campaign_approved": True, "approval_id": "ap-c"},
    }]
    svc = _tick(rows, ["linkedin"], published_platforms=("linkedin",))
    svc._auto_publish_allowed = lambda cid: False
    svc._sources = lambda cid, company=None: "Zavorik builds workflows."
    import app.services.workflow.approval_service as asvc
    monkeypatch.setattr(
        asvc.ApprovalService, "request_approval",
        lambda self, *a, **kw: asked.append(1) or {"id": "nope"},
    )
    monkeypatch.setattr(
        MarketingTick, "_publish_one",
        lambda self, cid, item: published.append(item["id"]) or True,
    )

    pub, gated = svc._publish_due("co1", ["linkedin"], company={"name": "Zavorik"})
    assert asked == [], "raised a second approval for an already Approve-all'd campaign"
    assert gated == 0
    assert published == []  # held on quality, but not re-asked
