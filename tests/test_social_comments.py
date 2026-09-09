"""Which comments an agent may answer in public without asking.

A reply under a post is published, permanent and speaks as the company. The interesting
question was never "auto or manual" - it is where the line sits, and the line is the
COMMENT, not the platform: "great post" and "why did you charge me twice" arrive in the
same list and cannot be treated the same way.

So these tests are mostly about refusing. Getting the split wrong in the cautious
direction costs a slow reply. Getting it wrong the other way argues with a customer, in
public, in the founder's name - and a cap on how many replies go out is what keeps one
misjudgement from becoming forty.
"""

import pytest

from app.services.social import social_comments_service as scs
from app.services.social.social_comments_service import SocialCommentsService


@pytest.fixture
def svc(monkeypatch):
    """The real service with the network replaced - the judgement stays under test."""
    s = SocialCommentsService("co-1")
    s.sent: list[dict] = []                                      # type: ignore[attr-defined]
    monkeypatch.setattr(SocialCommentsService, "_connected", lambda self, p: p == "instagram")
    monkeypatch.setattr(SocialCommentsService, "_recent_posts",
                        lambda self, p: [{"id": "p1", "text": "New drop is live"}])
    monkeypatch.setattr(SocialCommentsService, "_comments",
                        lambda self, p, post: [{"id": "c1", "text": "love it"}])

    def fake_reply(self, platform, post, verdict):
        s.sent.append(verdict)                                   # type: ignore[attr-defined]
        return True

    monkeypatch.setattr(SocialCommentsService, "_reply", fake_reply)
    # The database is not the subject here. Nothing has been seen before, nothing is
    # written down, and no campaign triggers are configured - so what remains under test
    # is the judgement about each comment.
    monkeypatch.setattr(SocialCommentsService, "_already_handled", lambda self, p, ids: set())
    monkeypatch.setattr(SocialCommentsService, "_record", lambda *a, **k: None)
    monkeypatch.setattr(SocialCommentsService, "_triggers", lambda self: [])
    return s


def _verdicts(monkeypatch, rows):
    monkeypatch.setattr(SocialCommentsService, "_classify", lambda self, p, post, c: rows)


def test_a_safe_comment_is_answered(svc, monkeypatch):
    _verdicts(monkeypatch, [{"comment_id": "c1", "safe": True, "reply": "Thank you!"}])
    out = svc.sweep()
    assert len(out["replied"]) == 1
    assert out["waiting"] == []


def test_a_complaint_waits_for_a_human(svc, monkeypatch):
    _verdicts(monkeypatch, [{"comment_id": "c1", "safe": False,
                             "reply": "Sorry about that - can you DM us?",
                             "reason": "complaint"}])
    out = svc.sweep()
    assert out["replied"] == []
    assert len(out["waiting"]) == 1
    # The draft is still written - the founder edits and sends, they do not start blank.
    assert out["waiting"][0]["reply"]


def test_an_undecided_verdict_counts_as_unsafe(svc, monkeypatch):
    """A model that omits `safe`, or hedges with a string, has not decided - and undecided
    must mean a human looks. This is the single assertion most likely to save a customer
    relationship, because it is the shape a drifting model returns."""
    for hedge in ({}, {"safe": "maybe"}, {"safe": "true"}, {"safe": None}, {"safe": 1}):
        _verdicts(monkeypatch, [{"comment_id": "c1", "reply": "Thanks!", **hedge}])
        out = svc.sweep()
        assert out["replied"] == [], f"{hedge} was treated as safe"


def test_the_number_of_unattended_replies_is_capped(svc, monkeypatch):
    """The cap does not replace the classifier - it bounds the damage when it is wrong."""
    _verdicts(monkeypatch, [{"comment_id": f"c{i}", "safe": True, "reply": "Thanks!"}
                            for i in range(40)])
    out = svc.sweep()
    assert len(out["replied"]) == scs.MAX_AUTO_REPLIES
    assert len(out["waiting"]) == 40 - scs.MAX_AUTO_REPLIES


def test_auto_reply_can_be_turned_off_entirely(svc, monkeypatch):
    _verdicts(monkeypatch, [{"comment_id": "c1", "safe": True, "reply": "Thanks!"}])
    out = svc.sweep(auto_reply=False)
    assert out["replied"] == []
    assert len(out["waiting"]) == 1


def test_a_failed_send_is_reported_not_swallowed(svc, monkeypatch):
    """Silently counting a reply that never posted would tell a founder their community
    was answered when it was not."""
    monkeypatch.setattr(SocialCommentsService, "_reply", lambda *a, **k: False)
    _verdicts(monkeypatch, [{"comment_id": "c1", "safe": True, "reply": "Thanks!"}])
    out = svc.sweep()
    assert out["replied"] == []
    assert "needs a human" in out["waiting"][0]["reason"]


def test_a_verdict_with_no_reply_is_skipped(svc, monkeypatch):
    _verdicts(monkeypatch, [{"comment_id": "c1", "safe": True, "reply": ""}])
    out = svc.sweep()
    assert out["replied"] == [] and out["waiting"] == []
    assert len(out["ignored"]) == 1


def test_an_unconnected_platform_is_named_not_silently_dropped(svc, monkeypatch):
    _verdicts(monkeypatch, [])
    out = svc.sweep()
    assert set(out["not_connected"]) == {"linkedin", "facebook"}


def test_one_platform_failing_does_not_stop_the_others(monkeypatch):
    """This runs unattended. An outage on Instagram must not cost Facebook its sweep."""
    s = SocialCommentsService("co-1")
    monkeypatch.setattr(SocialCommentsService, "_connected", lambda self, p: True)

    def posts(self, platform):
        if platform == "instagram":
            raise RuntimeError("instagram is down")
        return [{"id": "p1", "text": "hi"}]

    monkeypatch.setattr(SocialCommentsService, "_recent_posts", posts)
    monkeypatch.setattr(SocialCommentsService, "_comments",
                        lambda self, p, post: [{"id": "c1", "text": "nice"}])
    monkeypatch.setattr(SocialCommentsService, "_classify",
                        lambda self, p, post, c: [{"comment_id": "c1", "safe": True,
                                                   "reply": "Thanks!"}])
    monkeypatch.setattr(SocialCommentsService, "_reply", lambda *a, **k: True)
    monkeypatch.setattr(SocialCommentsService, "_already_handled", lambda self, p, ids: set())
    monkeypatch.setattr(SocialCommentsService, "_record", lambda *a, **k: None)
    monkeypatch.setattr(SocialCommentsService, "_triggers", lambda self: [])

    out = s.sweep()
    assert "instagram" in out["not_connected"]
    assert {r["platform"] for r in out["replied"]} == {"linkedin", "facebook"}


def test_unknown_payload_shapes_yield_nothing_rather_than_crashing():
    """Three vendors nest their payloads three ways and change them unannounced. Inside a
    scheduled pass, "I did not understand that" has to be an empty list, not an exception."""
    for junk in (None, "text", {"weird": {"deep": 1}}, {"data": []}, 42):
        assert SocialCommentsService._extract(junk, kind="comments") == []


def test_a_failed_dm_list_is_not_an_empty_inbox(monkeypatch):
    """Pipedream has no list-DMs action. That used to walk as [] conversations, so the
    unattended pass reported a quiet inbox when it had never opened one."""
    s = SocialCommentsService("co-1")
    monkeypatch.setattr(SocialCommentsService, "_connected", lambda self, p: True)
    monkeypatch.setattr(SocialCommentsService, "_run",
                        lambda self, plat, cap, props: {
                            "success": False,
                            "error": "Instagram can't do that on this workspace.",
                            "detail": "capability social.list_dms.instagram unmapped for pipedream",
                        })
    out = s.sweep_dms(platforms=("instagram",), auto_reply=False)
    assert out["replied"] == [] and out["waiting"] == []
    assert "instagram" in out["not_connected"]


def test_a_successful_empty_dm_inbox_is_not_skipped(monkeypatch):
    s = SocialCommentsService("co-1")
    monkeypatch.setattr(SocialCommentsService, "_connected", lambda self, p: True)
    monkeypatch.setattr(SocialCommentsService, "_run",
                        lambda self, plat, cap, props: {"success": True, "data": []})
    out = s.sweep_dms(platforms=("instagram",), auto_reply=False)
    assert out["not_connected"] == []
    assert out["replied"] == [] and out["waiting"] == []


# ── What was added on top: memory, campaign triggers, tagging, moderation ───────

def test_a_comment_answered_yesterday_is_not_answered_again(svc, monkeypatch):
    """The sweep runs daily over the same recent posts, so it meets the same comments.
    Replying twice under a real customer's comment is the worst thing this can do."""
    monkeypatch.setattr(SocialCommentsService, "_already_handled",
                        lambda self, p, ids: {"c1"})
    _verdicts(monkeypatch, [{"comment_id": "c1", "safe": True, "reply": "Thanks!"}])
    out = svc.sweep()
    assert out["replied"] == [] and out["waiting"] == []


def test_when_we_cannot_tell_what_was_answered_we_answer_nothing(monkeypatch):
    """Fail CLOSED. A database blip should cost a quiet day, not a duplicate reply under
    every comment on every recent post."""
    s = SocialCommentsService("co-1")
    monkeypatch.setattr(SocialCommentsService, "_connected", lambda self, p: p == "instagram")
    monkeypatch.setattr(SocialCommentsService, "_recent_posts",
                        lambda self, p: [{"id": "p1", "text": "hi"}])
    monkeypatch.setattr(SocialCommentsService, "_comments",
                        lambda self, p, post: [{"id": "c1", "text": "nice"}])
    monkeypatch.setattr(SocialCommentsService, "_triggers", lambda self: [])
    monkeypatch.setattr(SocialCommentsService, "_record", lambda *a, **k: None)
    # The real _already_handled, with the table unreachable.
    monkeypatch.setattr(SocialCommentsService, "_classify",
                        lambda self, p, post, c: [{"comment_id": "c1", "safe": True,
                                                   "reply": "Thanks!"}])
    monkeypatch.setattr(SocialCommentsService, "_reply", lambda *a, **k: True)
    out = s.sweep()
    assert out["replied"] == []


def test_a_campaign_keyword_sends_the_dm_without_asking_a_model(svc, monkeypatch):
    """"Comment SALE and I'll DM you the link" - the founder published that keyword in
    their own caption. Matching it literally is their trigger firing, not us guessing."""
    sent: list = []
    monkeypatch.setattr(SocialCommentsService, "_triggers", lambda self: [
        {"keyword": "SALE", "dm_message": "Here's the link!", "platforms": ["instagram"]}])
    monkeypatch.setattr(SocialCommentsService, "_comments",
                        lambda self, p, post: [{"id": "c9", "text": "SALE please",
                                                "author": "u1"}])
    monkeypatch.setattr(SocialCommentsService, "_send_dm",
                        lambda self, plat, to, msg: sent.append((to, msg)) or True)
    # If the classifier ran on this comment the trigger did not take priority.
    monkeypatch.setattr(SocialCommentsService, "_classify",
                        lambda self, p, post, c: pytest.fail("classifier should be skipped"))
    out = svc.sweep()
    assert sent == [("u1", "Here's the link!")]
    assert len(out["dms_sent"]) == 1


def test_a_trigger_for_another_platform_does_not_fire(svc, monkeypatch):
    monkeypatch.setattr(SocialCommentsService, "_triggers", lambda self: [
        {"keyword": "SALE", "dm_message": "link", "platforms": ["facebook"]}])
    monkeypatch.setattr(SocialCommentsService, "_comments",
                        lambda self, p, post: [{"id": "c9", "text": "SALE", "author": "u1"}])
    _verdicts(monkeypatch, [])
    out = svc.sweep()
    assert out["dms_sent"] == []


def test_a_failed_dm_is_not_counted_as_sent(svc, monkeypatch):
    monkeypatch.setattr(SocialCommentsService, "_triggers", lambda self: [
        {"keyword": "SALE", "dm_message": "link", "platforms": ["instagram"]}])
    monkeypatch.setattr(SocialCommentsService, "_comments",
                        lambda self, p, post: [{"id": "c9", "text": "SALE", "author": "u1"}])
    monkeypatch.setattr(SocialCommentsService, "_send_dm", lambda *a, **k: False)
    _verdicts(monkeypatch, [])
    out = svc.sweep()
    assert out["dms_sent"] == [] and len(out["waiting"]) == 1


def test_spam_is_flagged_and_never_replied_to(svc, monkeypatch):
    """And never deleted. Delete is the only moderation action these platforms expose and
    it cannot be undone - removing a real complaint misread as spam is worse than leaving
    spam up for a day."""
    _verdicts(monkeypatch, [{"comment_id": "c1", "safe": True, "reply": "Thanks!",
                             "tags": ["spam"]}])
    out = svc.sweep()
    assert out["replied"] == []
    assert len(out["spam"]) == 1
    assert svc.sent == []                                        # type: ignore[attr-defined]


def test_what_was_decided_is_written_down(svc, monkeypatch):
    """Classification was being made and thrown away, so no report could ever say
    "12 buying interest, 5 complaints" - the judgement existed, the record did not."""
    written: list = []
    monkeypatch.setattr(SocialCommentsService, "_record",
                        lambda self, plat, kind, item, verdict, action:
                        written.append((action, verdict.get("tags"))))
    _verdicts(monkeypatch, [{"comment_id": "c1", "safe": True, "reply": "Thanks!",
                             "tags": ["praise"], "sentiment": "positive"}])
    svc.sweep()
    assert written == [("replied", ["praise"])]


def test_voice_learning_only_reads_replies_a_human_stood_behind(monkeypatch):
    """Learning from our own auto-replies would teach the model to imitate itself, and any
    drift would compound with nobody having agreed to a word of it."""
    captured: dict = {}

    class FakeQuery:
        def select(self, *a, **k): return self
        def eq(self, col, val): captured[col] = val; return self
        def order(self, *a, **k): return self
        def limit(self, *a, **k): return self
        def execute(self): return type("R", (), {"data": []})()
        @property
        def not_(self): return self
        def is_(self, *a, **k): return self

    import app.db.client as db
    monkeypatch.setattr(db.supabase, "table", lambda name: FakeQuery())
    SocialCommentsService("co-1")._voice_samples()
    assert captured.get("human_approved") is True
