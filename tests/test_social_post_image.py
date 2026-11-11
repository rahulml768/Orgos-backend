"""A social post with an actual picture in it.

`schedule_social_post` took `media_notes` - prose like "carousel, 3 slides" - so nothing an
approval carried could ever be published with an image. Jordan generated visuals the whole
time; they sat behind an authenticated endpoint that no platform can read.

Two things follow from that, and both are guarded here.

Instagram has NO text-only post. Queueing one produces an approval a founder signs off and
a publish that cannot succeed - and the failure lands last, after they have been told it is
scheduled. Refusing at scheduling time is the honest moment.

The image has to be reachable by META'S servers, not by our users, and the obvious answer -
a public bucket - would leave every image a company ever generated readable by anyone who
guessed a path, including drafts never posted. So the link is signed and short-lived, and
the asset is checked against the caller's own workspace before any of that happens.
"""

import pytest

from app.services.content import social_media_upload as upload


class FakeBucket:
    def __init__(self, store):
        self.store = store

    def upload(self, key, data, opts=None):
        self.store["uploaded"] = key
        return {}

    def create_signed_url(self, key, ttl):
        self.store["ttl"] = ttl
        return {"signedURL": f"/storage/v1/object/sign/{key}?token=abc"}


@pytest.fixture
def staged(tmp_path, monkeypatch):
    """One real image on disk, owned by co-1, with storage stubbed."""
    img = tmp_path / "asset.png"
    img.write_bytes(b"\x89PNG\r\n")
    store: dict = {}

    import app.db.client as db
    monkeypatch.setattr(db.supabase.storage, "from_", lambda name: FakeBucket(store))

    import app.services.content.asset_generation_service as ags

    class FakeAssets:
        def get_asset(self, asset_id):
            if asset_id == "a1":
                return {"id": "a1", "company_id": "co-1", "file_path": str(img)}
            if asset_id == "theirs":
                return {"id": "theirs", "company_id": "co-2", "file_path": str(img)}
            if asset_id == "gone":
                return {"id": "gone", "company_id": "co-1",
                        "file_path": str(tmp_path / "missing.png")}
            return None

    monkeypatch.setattr(ags, "AssetGenerationService", FakeAssets)
    return store


def test_a_generated_image_becomes_a_link_meta_can_fetch(staged):
    out = upload.publishable_url("co-1", "a1")
    assert out["ok"] is True
    assert out["url"].startswith("http")
    assert staged["uploaded"].startswith("co-1/a1")


def test_the_link_expires(staged):
    """Signed and short-lived, not public. A permanent link would make every image a
    company ever generated readable by anyone who guessed the path."""
    upload.publishable_url("co-1", "a1")
    assert staged["ttl"] == upload.SIGNED_URL_TTL_SECONDS
    assert upload.SIGNED_URL_TTL_SECONDS <= 3600


def test_another_workspaces_image_is_refused(staged):
    """The company comes from the caller's session; the asset id is just an argument. Only
    the first of those is trustworthy."""
    out = upload.publishable_url("co-1", "theirs")
    assert out["ok"] is False
    assert "another workspace" in out["error"]
    assert "uploaded" not in staged


@pytest.mark.parametrize("asset_id,fragment", [
    ("nope", "no asset with that id"),
    ("gone", "missing on disk"),
])
def test_a_missing_image_says_so_rather_than_raising(staged, asset_id, fragment):
    """This runs inside a scheduling call - a traceback here would abort a post rather
    than explain itself."""
    out = upload.publishable_url("co-1", asset_id)
    assert out["ok"] is False and fragment in out["error"]


# ── The scheduler's side ────────────────────────────────────────────────────────

def _quinn(monkeypatch):
    from app.agents.marketing.social_media_manager import SocialMediaManager

    q = SocialMediaManager.__new__(SocialMediaManager)
    q.company_id = "co-1"
    q.node = {"name": "Quinn", "department_id": None}
    # `_dept_id` is a read-only property on the agent; patch the class rather than the
    # instance so the real scheduling code runs unchanged.
    monkeypatch.setattr(SocialMediaManager, "_dept_id", property(lambda self: None))
    monkeypatch.setattr(SocialMediaManager, "_auto_save", lambda self, *a, **k: None)
    q.account_post_limits = lambda: dict(q.POST_LIMITS)
    # Instagram is not run right now (ACTIVE_PLATFORMS); its rules are kept for the day it is,
    # so these tests switch it on.
    import app.agents.marketing.social_media_manager as smm
    monkeypatch.setattr(smm, "ACTIVE_PLATFORMS", smm.ACTIVE_PLATFORMS + ("instagram",))
    return q


def test_instagram_refuses_a_post_with_no_image(monkeypatch):
    """The API has no text-only post. Queueing one buys an approval and a failure."""
    q = _quinn(monkeypatch)
    out, _ = q._schedule_social_post({"platform": "instagram", "post_copy": "hello"})
    assert not out.get("success")
    assert "no text-only post" in out["error"]


def test_instagram_refuses_an_image_it_cannot_publish(monkeypatch):
    q = _quinn(monkeypatch)
    monkeypatch.setattr(upload, "publishable_url",
                        lambda cid, aid: {"ok": False, "error": "the image file is missing"})
    out, _ = q._schedule_social_post({"platform": "instagram", "post_copy": "hi",
                                      "asset_id": "a1"})
    assert not out.get("success")
    assert "missing" in out["error"]


def test_other_platforms_still_allow_text_only(monkeypatch):
    """Only Instagram has this constraint - imposing it everywhere would break LinkedIn,
    where a text post is the normal case."""
    q = _quinn(monkeypatch)
    captured: dict = {}

    import app.services.workflow.approval_service as aps

    class FakeApprovals:
        def request_approval(self, **kw):
            captured.update(kw)
            return {"id": "ap1"}

    monkeypatch.setattr(aps, "ApprovalService", FakeApprovals)
    out, _ = q._schedule_social_post({"platform": "linkedin", "post_copy": "hello"})
    assert "error" not in out
    assert captured["payload"]["image_url"] is None


def test_scheduling_keeps_full_valid_linkedin_copy(monkeypatch):
    from types import SimpleNamespace
    q = _quinn(monkeypatch)
    q.improve_before_showing = lambda copy, **kw: copy
    q.provider_connected = lambda platform: True
    approvals, calendar = [], []
    monkeypatch.setattr("app.services.workflow.approval_service.ApprovalService", lambda:
                        SimpleNamespace(request_approval=lambda **kw: approvals.append(kw) or {"id": "ap"}))
    monkeypatch.setattr("app.services.scheduling.calendar_service.CalendarService", lambda:
                        SimpleNamespace(create_item=lambda cid, row: calendar.append(row) or {"id": "cal"},
                                        update_item=lambda *a: None))
    copy = "A useful workflow. " * 140
    assert 2000 < len(copy.strip()) < 3000
    result, _ = q._schedule_social_post({"platform": "LinkedIn", "post_copy": copy,
                                        "scheduled_at": "2026-10-01T10:00:00Z"})
    assert result["success"]
    assert approvals[0]["payload"]["post_copy"] == copy.strip()
    assert calendar[0]["body"] == copy.strip()


def test_scheduling_checks_final_rewritten_copy_against_x_limit(monkeypatch):
    q = _quinn(monkeypatch)
    # Distinct words: a repeated one ("long long long ...") is collapsed by the stutter clean-up
    # before the count, which made this test pass a 5-character post.
    q.improve_before_showing = lambda copy, **kw: " ".join(f"word{i}" for i in range(100))
    result, _ = q._schedule_social_post({"platform": "X", "post_copy": "Short caption"})
    assert "280 limit" in result["error"]


def test_the_approval_carries_the_image_not_a_note_about_one(monkeypatch):
    """`media_notes` was always prose. The publisher needs something it can post."""
    q = _quinn(monkeypatch)
    captured: dict = {}

    import app.services.workflow.approval_service as aps

    class FakeApprovals:
        def request_approval(self, **kw):
            captured.update(kw)
            return {"id": "ap1"}

    monkeypatch.setattr(aps, "ApprovalService", FakeApprovals)
    monkeypatch.setattr(upload, "publishable_url",
                        lambda cid, aid: {"ok": True, "url": "https://signed/img.png"})
    q._schedule_social_post({"platform": "instagram", "post_copy": "hi", "asset_id": "a1"})
    assert captured["payload"]["image_url"] == "https://signed/img.png"
    assert captured["payload"]["asset_id"] == "a1"


def test_a_channel_that_is_not_run_is_refused_with_a_reason(monkeypatch):
    q = _quinn(monkeypatch)
    import app.agents.marketing.social_media_manager as smm
    monkeypatch.setattr(smm, "ACTIVE_PLATFORMS", ("linkedin", "twitter"))
    result, _ = q._schedule_social_post({"platform": "facebook", "post_copy": "Hello"})
    assert not result.get("success") and "LinkedIn and X" in str(result)
