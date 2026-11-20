"""Content that was written, approved-in-principle, and never published.

The production state these two services were written for: seventeen `marketing_calendar_items`
with `platform` NULL and `scheduled_at` NULL, five `social_post` approvals pending since
15 July, two spend approvals pending since 10 July. Nothing errored. The autonomous pass is
barred from publishing by design, so it wrote content, raised an approval, and stopped - and
the approval was announced once, at creation, into a channel nobody watched.

So: MarketingTick gives content a channel and a time and publishes what is waiting on
nothing we do not already have; ApprovalSLA re-asks about what is still live and retires
what is not.

The tests that matter most here are the ones about where automation STOPS - a tick that
publishes something it should have asked about is far worse than the silence it replaced.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services.workflow import approval_sla_service as sla_mod
from app.services.workflow.approval_sla_service import (
    MAX_ESCALATIONS, PUBLISH_TYPES, ApprovalSLA, expiry_for, ttl_hours_for)
from app.services.marketing_tick_service import (
    MIN_BODY_CHARS, MarketingTick)

NOW = datetime.now(timezone.utc)


def _iso(delta_hours: float) -> str:
    return (NOW + timedelta(hours=delta_hours)).isoformat()


# ── Shelf life ───────────────────────────────────────────────────────────────

def test_only_things_that_go_out_get_a_shelf_life():
    """An agent review has no natural expiry; a launch post does."""
    assert ttl_hours_for("social_post") and ttl_hours_for("multi_channel_post")
    assert ttl_hours_for("agent_review") is None
    assert ttl_hours_for("hiring_step_action") is None
    assert expiry_for("agent_review") is None
    assert expiry_for("social_post") > NOW.isoformat()


def test_a_social_post_expires_sooner_than_a_landing_page():
    """A post is tied to a week's news; a page is tied to a launch weeks out."""
    assert ttl_hours_for("social_post") < ttl_hours_for("landing_page_publish")


def test_raising_a_publish_approval_stamps_an_expiry(monkeypatch):
    seen = {}
    from app.services.workflow.approval_service import ApprovalService

    svc = ApprovalService()
    monkeypatch.setattr(svc, "_approvals", type("R", (), {
        "create": staticmethod(lambda *a, **kw: seen.update(kw) or None)})())
    svc.request_approval("co1", "Publish linkedin post: Launch", "social_post",
                         {"platform": "linkedin", "post_copy": "Launch day: the waitlist opens."})
    assert seen.get("expires_at"), "no shelf life recorded - it can never be retired"


# ── Expiry must not bin what predates it ─────────────────────────────────────

def _sla(pending, writes):
    svc = ApprovalSLA()
    svc._approvals = type("R", (), {
        "get_by_company": staticmethod(lambda cid, status=None: pending),
        "update_routing": staticmethod(
            lambda aid, cid, fields: writes.append((aid, fields)) or {"id": aid}),
    })()
    svc._companies = type("C", (), {
        "get_all": staticmethod(lambda: [{"id": "co1", "owner_id": "o1"}]),
        "find_one": staticmethod(lambda **kw: {"id": "co1", "owner_id": "o1"}),
    })()
    return svc


def test_an_approval_with_no_expiry_is_never_touched(monkeypatch):
    """The rows already in the table were raised before any shelf life existed. Nobody
    agreed to a deadline for them, so a sweep must not bin a month of pending decisions."""
    writes = []
    svc = _sla([{"id": "a1", "type": "social_post", "status": "pending",
                 "created_at": _iso(-24 * 40), "expires_at": None, "payload": {}}], writes)
    monkeypatch.setattr(svc, "_escalate_after_hours", lambda cid: None)

    assert svc.run_for_company("co1")["expired"] == 0
    assert writes == [], "expired an approval that carried no expiry"


def test_an_expired_approval_leaves_the_queue(monkeypatch):
    writes = []
    svc = _sla([{"id": "a1", "type": "social_post", "status": "pending",
                 "created_at": _iso(-24 * 10), "expires_at": _iso(-2), "payload": {}}], writes)
    monkeypatch.setattr(svc, "_escalate_after_hours", lambda cid: None)

    assert svc.run_for_company("co1")["expired"] == 1
    aid, fields = writes[0]
    assert aid == "a1" and fields["status"] == "expired"
    assert "no longer current" in fields["feedback"]


def test_an_expiring_approval_is_not_also_escalated(monkeypatch):
    """Interrupting the founder to ask about something on its way to the bin."""
    writes = []
    pushed = []
    svc = _sla([{"id": "a1", "type": "social_post", "status": "pending",
                 "created_at": _iso(-24 * 10), "expires_at": _iso(-2), "payload": {}}], writes)
    monkeypatch.setattr(svc, "_escalate_after_hours", lambda cid: 24.0)
    monkeypatch.setattr(svc, "_push", lambda *a, **kw: pushed.append(1) or True)

    r = svc.run_for_company("co1")
    assert r == {"escalated": 0, "expired": 1}
    assert pushed == []


# ── Escalation ───────────────────────────────────────────────────────────────

def test_only_things_going_out_are_escalated(monkeypatch):
    """An agent review is not time-critical; a launch post is worth interrupting for."""
    writes, pushed = [], []
    svc = _sla([
        {"id": "a1", "type": "agent_review", "status": "pending",
         "created_at": _iso(-24 * 5), "payload": {}},
        {"id": "a2", "type": "social_post", "status": "pending",
         "created_at": _iso(-24 * 5), "payload": {}},
    ], writes)
    monkeypatch.setattr(svc, "_escalate_after_hours", lambda cid: 24.0)
    monkeypatch.setattr(svc, "_push", lambda cid, a, now, **kw: pushed.append(a["id"]) or True)

    assert svc.run_for_company("co1")["escalated"] == 1
    assert pushed == ["a2"]


def test_a_fresh_approval_is_not_nagged(monkeypatch):
    writes, pushed = [], []
    svc = _sla([{"id": "a1", "type": "social_post", "status": "pending",
                 "created_at": _iso(-2), "payload": {}}], writes)
    monkeypatch.setattr(svc, "_escalate_after_hours", lambda cid: 24.0)
    monkeypatch.setattr(svc, "_push", lambda *a, **kw: pushed.append(1) or True)

    assert svc.run_for_company("co1")["escalated"] == 0


def test_nagging_stops_after_a_few_tries(monkeypatch):
    """Past this the silence IS the answer. Nagging forever teaches them to mute the
    channel, which costs every future approval too."""
    writes, pushed = [], []
    svc = _sla([{"id": "a1", "type": "social_post", "status": "pending",
                 "created_at": _iso(-24 * 30),
                 "payload": {"sla_escalations": MAX_ESCALATIONS,
                             "sla_escalated_at": _iso(-24 * 5)}}], writes)
    monkeypatch.setattr(svc, "_escalate_after_hours", lambda cid: 24.0)
    monkeypatch.setattr(svc, "_push", lambda *a, **kw: pushed.append(1) or True)

    assert svc.run_for_company("co1")["escalated"] == 0
    assert pushed == []


def test_escalation_carries_the_copy_not_just_the_title():
    """The point is deciding from the phone without opening the app."""
    detail = sla_mod._preview("social_post",
                              {"platform": "linkedin", "post_copy": "The actual post text."})
    assert "The actual post text." in detail and "linkedin" in detail
    multi = sla_mod._preview("multi_channel_post", {"variants": [
        {"platform": "linkedin", "post_copy": "Variant copy here."},
        {"platform": "twitter", "post_copy": "Shorter."}]})
    assert "linkedin" in multi and "twitter" in multi and "Variant copy here." in multi


def test_the_age_is_named_because_the_number_is_what_lands():
    assert sla_mod._age_phrase(_iso(-72), NOW) == "3 days"
    assert sla_mod._age_phrase(_iso(-5), NOW) == "5 hours"


def test_bulk_triage_is_dry_by_default():
    """Binning a month of somebody's pending decisions is a call for a person."""
    writes = []
    svc = _sla([{"id": "a1", "type": "social_post", "status": "pending",
                 "created_at": _iso(-24 * 40), "expires_at": None, "payload": {}}], writes)
    out = svc.triage_undated("co1", older_than_hours=24 * 7)
    assert out["matched"] == 1 and out["expired"] == 0 and out["dry_run"] is True
    assert writes == [], "dry run wrote to the database"


# ── MarketingTick: place and fan out ─────────────────────────────────────────

def _tick(drafts, connected, *, created=None, updated=None, published_platforms=()):
    svc = MarketingTick()
    svc._calendar = type("Cal", (), {
        "list_unscheduled_drafts": staticmethod(lambda cid, limit=50: list(drafts)),
        "list_range": staticmethod(lambda cid, s, e, status=None: []),
        "update_item": staticmethod(
            lambda iid, cid, patch: (updated.append((iid, patch)) if updated is not None
                                     else None) or {"id": iid}),
        "create_item": staticmethod(
            lambda rec: (created.append(rec) if created is not None else None)
            or {"id": f"new-{len(created or [1])}"}),
    })()
    svc._companies = type("C", (), {
        "get_all": staticmethod(lambda: [{"id": "co1", "owner_id": "o1"}]),
        "find_one": staticmethod(lambda **kw: {"id": "co1", "name": "Agentra"}),
    })()
    svc.connected_channels = lambda cid: list(connected)
    svc._enabled = lambda cid: True
    svc._has_published_before = lambda cid, p: p in published_platforms
    return svc


def test_no_connected_channel_means_nothing_is_placed():
    """Placing content on a channel that is not connected is how seventeen items ended up
    with nowhere to go."""
    created, updated = [], []
    svc = _tick([{"id": "i1", "body": "x" * 300, "title": "T"}], [],
                created=created, updated=updated)
    r = svc.run_for_company("co1")
    assert r["skipped"] and r["reason"] == "no channel connected"
    assert created == [] and updated == []


def test_one_piece_becomes_one_variant_per_connected_channel():
    """A single Feature Launch produced three separate approvals because one item was one
    channel. One piece, one variant each, one origin."""
    created, updated = [], []
    svc = _tick([{"id": "i1", "body": "x" * 300, "title": "Feature Launch"}],
                ["linkedin", "twitter"], created=created, updated=updated)
    r = svc.run_for_company("co1")

    assert r["placed"] == 1 and r["fanned_out"] == 1
    _, patch = updated[0]
    assert patch["platform"] == "linkedin"
    assert patch["status"] == "scheduled"
    assert patch["scheduled_at"], "placed with no time is still unpublishable"
    assert patch["metadata"]["origin_item_id"] == "i1"
    assert created[0]["platform"] == "twitter"
    assert created[0]["metadata"]["origin_item_id"] == "i1", "variant lost its origin"


def test_a_title_with_no_copy_is_not_content_yet():
    created, updated = [], []
    svc = _tick([{"id": "i1", "body": "", "title": "Feature Launch"}], ["linkedin"],
                created=created, updated=updated)
    assert svc.run_for_company("co1")["placed"] == 0
    assert updated == []


def test_two_posts_do_not_land_on_one_channel_at_one_minute():
    created, updated = [], []
    svc = _tick([{"id": "i1", "body": "a" * 300, "title": "A"},
                 {"id": "i2", "body": "b" * 300, "title": "B"}],
                ["linkedin"], created=created, updated=updated)
    svc.run_for_company("co1")
    times = [p["scheduled_at"] for _, p in updated]
    assert len(set(times)) == len(times), "stacked two posts on one channel at one time"


def test_placement_uses_the_companys_clock(monkeypatch):
    """A slot on the server's hour means a post aimed at their morning goes out at night."""
    from app.services.company import company_clock

    monkeypatch.setattr(company_clock, "company_timezone",
                        lambda cid, company=None: "Asia/Kolkata")
    kolkata = MarketingTick._local_publish_time("co1")
    monkeypatch.setattr(company_clock, "company_timezone",
                        lambda cid, company=None: "America/New_York")
    new_york = MarketingTick._local_publish_time("co1")
    assert kolkata != new_york


# ── MarketingTick: where it STOPS ────────────────────────────────────────────

_GOOD = "We built a workflow studio. " * 12


def test_auto_publish_is_off_until_a_workspace_turns_it_on():
    """Publishing to a real audience on nine companies' behalf is not a default."""
    svc = _tick([], ["linkedin"], published_platforms=("linkedin",))
    reason = svc._why_not_unattended(
        "co1", {"platform": "linkedin", "body": _GOOD}, "sources", auto=False)
    assert reason and "auto-publish is off" in reason


def test_the_first_post_on_a_channel_waits_for_a_person():
    """Nobody has yet watched this system speak in public as this company."""
    svc = _tick([], ["linkedin"], published_platforms=())
    reason = svc._why_not_unattended(
        "co1", {"platform": "linkedin", "body": _GOOD}, "sources", auto=True)
    assert reason and "nothing has been published to linkedin" in reason


def test_a_fragment_is_not_published_unattended():
    """Almost always a title saved into body by mistake - this is how the account posts
    the words "Feature Launch" and nothing else."""
    svc = _tick([], ["linkedin"], published_platforms=("linkedin",))
    reason = svc._why_not_unattended(
        "co1", {"platform": "linkedin", "body": "x" * (MIN_BODY_CHARS - 1)},
        "sources", auto=True)
    assert reason and "too short" in reason


def test_an_unsourced_claim_waits():
    """The failure mode is not an ugly post, it is a false one."""
    svc = _tick([], ["linkedin"], published_platforms=("linkedin",))
    body = ("Trusted by teams worldwide, our industry-leading platform is rated #1. "
            "We are the best-in-class choice for hybrid teams everywhere. " * 3)
    reason = svc._why_not_unattended("co1", {"platform": "linkedin", "body": body},
                                     "Agentra - a workflow product.", auto=True)
    assert reason and "unsourced claim" in reason


def test_every_safety_gate_can_be_satisfied(monkeypatch):
    """With the safety gates clear AND the critic satisfied, nothing else holds it back -
    otherwise the tick could never publish anything and the whole path is dead code.

    The critic is stubbed here on purpose. Its own behaviour is covered in
    test_content_critic.py; what this asserts is that the OTHER gates - auto flag, length,
    proven channel, claim checks - can all pass at once. Left unstubbed this test asserted
    `_GOOD` was good enough, and `_GOOD` is "We built a workflow studio." twelve times over:
    no specific, no view, nothing only this company could say. The critic held it, which was
    the critic being right and the test being wrong.
    """
    import app.services.content.content_critic as cc

    monkeypatch.setattr(cc.ContentCritic, "review",
                        lambda self, *a, **kw: cc.Critique(cc.PUBLISH_FLOOR + 1))
    svc = _tick([], ["linkedin"], published_platforms=("linkedin",))
    assert svc._why_not_unattended(
        "co1", {"platform": "linkedin", "body": _GOOD},
        "Agentra builds a workflow studio for hybrid teams.",
        auto=True, company_name="Agentra") is None


def test_vacuous_copy_is_held_even_when_every_safety_gate_passes(monkeypatch):
    """Safe is not the same as worth publishing - the gap the critic exists to close.

    The critic's verdict is stubbed to a below-floor score rather than measured live. What
    this test owns is that the publish gate CONSULTS the critic and turns a low score into a
    hold with a reason attached. Left unstubbed it made a real model call on a borderline
    sample and passed or failed with the weather; what the critic scores is settled
    deterministically in test_content_critic.py, and calibrated over 40 samples in
    scripts/calibrate_content_critic.py.
    """
    import app.services.content.content_critic as cc

    monkeypatch.setattr(cc.ContentCritic, "review", lambda self, *a, **kw: cc.Critique(
        cc.PUBLISH_FLOOR - 1, findings=["nothing here anyone could disagree with"],
        fix="Say how long it actually took."))
    svc = _tick([], ["linkedin"], published_platforms=("linkedin",))
    reason = svc._why_not_unattended(
        "co1", {"platform": "linkedin", "body": _GOOD},
        "Agentra builds a workflow studio for hybrid teams.",
        auto=True, company_name="Agentra")
    assert reason and "quality" in reason
    assert "disagree" in reason, "held the post without saying why"
    assert "Say how long it actually took." in reason, "held it without saying what would fix it"


def test_a_checker_that_cannot_run_is_not_a_pass(monkeypatch):
    svc = _tick([], ["linkedin"], published_platforms=("linkedin",))
    import app.services.content.claim_checks as cb
    monkeypatch.setattr(cb, "unsourced_claims",
                        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    reason = svc._why_not_unattended("co1", {"platform": "linkedin", "body": _GOOD},
                                     "src", auto=True)
    assert reason == "claim checks could not run"


# ── MarketingTick: one decision, not three ───────────────────────────────────

def test_a_held_variant_set_raises_exactly_one_approval(monkeypatch):
    """Three approvals for one piece meant the same decision three times, and in the real
    queue they approved none of them."""
    asked = []
    svc = _tick([], ["linkedin", "twitter", "instagram"])
    updated = []
    svc._calendar.update_item = staticmethod(
        lambda iid, cid, patch: updated.append((iid, patch)) or {"id": iid})

    import app.services.workflow.approval_service as asvc
    monkeypatch.setattr(asvc.ApprovalService, "request_approval",
                        lambda self, *a, **kw: asked.append((a, kw)) or {"id": "ap1"})

    held = [({"id": f"i{n}", "platform": p, "body": _GOOD, "title": "Feature Launch"},
             "auto-publish is off for this workspace")
            for n, p in enumerate(("linkedin", "twitter", "instagram"))]
    assert svc._raise_one_approval("co1", held) == 1
    assert len(asked) == 1, f"raised {len(asked)} approvals for one piece of content"

    (_, title, type_, payload), _kw = asked[0]
    assert type_ == "multi_channel_post"
    assert len(payload["variants"]) == 3
    assert payload["why_asked"], "the founder is asked without being told why"
    # Every variant stamped, so the next tick does not raise a second approval for the set.
    assert {iid for iid, _ in updated} == {"i0", "i1", "i2"}


def test_a_partial_multi_channel_publish_is_reported_as_partial(monkeypatch):
    """LinkedIn going live must not be reported as posted everywhere, and one channel
    refusing must not discard the one that worked."""
    from app.services.workflow.approval_service import ApprovalService

    svc = ApprovalService()
    monkeypatch.setattr(
        ApprovalService, "_execute_social_post",
        lambda self, p: ({"status": "published", "link": "u"}
                         if p["platform"] == "linkedin"
                         else {"status": "not_published", "error": "no permission"}))

    res = svc._execute_multi_channel_post({"company_id": "co1", "variants": [
        {"platform": "linkedin", "post_copy": "a"},
        {"platform": "twitter", "post_copy": "b"}]})
    assert res["status"] == "partially_published"
    assert "linkedin" in res["message"] and "twitter" in res["message"]
    by = {c["platform"]: c for c in res["channels"]}
    assert by["linkedin"]["status"] == "published"
    assert by["twitter"]["error"] == "no permission"


def test_publishing_reuses_the_approved_post_executor(monkeypatch):
    """An unattended publish and an approved one must not drift apart."""
    calls = []
    from app.services.workflow.approval_service import ApprovalService
    monkeypatch.setattr(ApprovalService, "_execute_social_post",
                        lambda self, p: calls.append(p) or {"status": "published"})

    updated = []
    svc = _tick([], ["linkedin"], updated=updated)
    svc._calendar.update_item = staticmethod(
        lambda iid, cid, patch: updated.append((iid, patch)) or {"id": iid})

    assert svc._publish_one("co1", {"id": "i1", "platform": "linkedin", "body": _GOOD})
    assert calls and calls[0]["platform"] == "linkedin"
    _, patch = updated[-1]
    assert patch["status"] == "published" and patch["published_at"]


def test_a_refused_publish_is_not_recorded_as_published(monkeypatch):
    calls = []
    from app.services.workflow.approval_service import ApprovalService
    monkeypatch.setattr(ApprovalService, "_execute_social_post",
                        lambda self, p: {"status": "not_published", "error": "no permission"})

    svc = _tick([], ["linkedin"])
    svc._calendar.update_item = staticmethod(
        lambda iid, cid, patch: calls.append(patch) or {"id": iid})
    assert svc._publish_one("co1", {"id": "i1", "platform": "linkedin", "body": _GOOD}) is False
    assert calls == [], "marked published when the platform refused it"


# ── The generic bucket: scheduled in the planner, unreachable in reality ──────

def test_a_platform_that_names_a_kind_not_a_channel_is_fanned_out():
    """The content planner writes platform 'social'. Nothing is ever connected to "social",
    so every is-it-connected check says no and the item is skipped on every tick, forever,
    without a line in any log. It looks scheduled and reaches nobody."""
    created, updated = [], []
    svc = _tick([], ["linkedin", "twitter"], created=created, updated=updated)
    bucket = {"id": "i1", "platform": "social", "content_type": "post",
              "status": "draft", "body": _GOOD, "title": "Did you know?",
              "scheduled_at": _iso(48)}
    svc._unplaced = lambda cid: [bucket]

    r = svc.run_for_company("co1")
    assert r["placed"] == 1 and r["fanned_out"] == 1
    _, patch = updated[0]
    assert patch["platform"] in ("linkedin", "twitter")
    assert patch["platform"] not in ("social",), "still pointing at a non-channel"


def test_a_time_the_planner_chose_is_kept():
    """It knew something about the week that a tick does not."""
    created, updated = [], []
    svc = _tick([], ["linkedin"], created=created, updated=updated)
    when = _iso(48)
    svc._unplaced = lambda cid: [{"id": "i1", "platform": "social", "content_type": "post",
                                  "status": "draft", "body": _GOOD, "title": "T",
                                  "scheduled_at": when}]
    svc.run_for_company("co1")
    _, patch = updated[0]
    assert patch["scheduled_at"][:16] == when[:16]


def test_a_blog_brief_is_not_turned_into_social_posts():
    """One blog brief fanned across four channels is four posts nobody wrote."""
    created, updated = [], []
    svc = _tick([], ["linkedin", "twitter"], created=created, updated=updated)
    svc._unplaced = lambda cid: [{"id": "i1", "platform": "blog", "content_type": "blog",
                                  "status": "draft", "body": _GOOD, "title": "A blog"}]
    r = svc.run_for_company("co1")
    assert r["placed"] == 0 and r["fanned_out"] == 0
    assert created == [] and updated == []


def test_an_editorial_brief_is_never_published_unattended():
    """The 12 real drafts carry a direction to a writer - "Focus on efficiency benefits",
    "Conversational tone" - not copy. MIN_BODY_CHARS is what stops that going out as a post."""
    svc = _tick([], ["linkedin"], published_platforms=("linkedin",))
    brief = "Eye-catching visual, highlight efficiency benefit"
    assert len(brief) < MIN_BODY_CHARS
    reason = svc._why_not_unattended("co1", {"platform": "linkedin", "body": brief},
                                     "sources", auto=True)
    assert reason and "too short" in reason
