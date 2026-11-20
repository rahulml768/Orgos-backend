"""What reaches the founder as a post is a post. Measured on a real workspace: plan slots with no
copy were marked scheduled, the publish tick raised approvals to post "", a holding reply sat in
a week's Approve-all card as a tweet, and Quinn's own copy skipped every check adapt runs while
the reply called a post queued that the tool had left out. Mocked: no database, no model."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.agents.marketing.social_media_manager import SocialMediaManager, _NOT_A_POST
from app.services.marketing_tick_service import MarketingTick
from app.services.scheduling.calendar_service import CalendarService
from app.services.workflow.approval_service import ApprovalService

HOLDING = "I don't have a confirmed price I can quote here - I'll check and come back rather than guess."
NOW = datetime.now(timezone.utc)


# ── the calendar ─────────────────────────────────────────────────────────────────

def _ingest(slots):
    made = []
    svc = CalendarService.__new__(CalendarService)
    svc._repo = SimpleNamespace(create_item=lambda r: made.append(r) or {"id": f"c{len(made)}", **r})
    svc._planned_keys = lambda cid: set()
    svc.ingest_agent_slots("co", "d", slots, author_name="Quinn", author_role="social_media_manager",
                           base_date=NOW)
    return made


def test_a_plan_slot_with_no_post_stays_a_draft_on_its_date():
    when = (NOW + timedelta(days=2)).isoformat()
    made = _ingest([{"theme": "Rainy runs", "platform": "twitter", "scheduled_at": when}])
    assert made[0]["status"] == "draft" and made[0]["scheduled_at"] == when


def test_a_slot_with_a_post_and_a_date_is_scheduled():
    made = _ingest([{"theme": "Rainy runs", "platform": "twitter", "copy": "Rain is not a rest day.",
                     "scheduled_at": (NOW + timedelta(days=2)).isoformat()}])
    assert made[0]["status"] == "scheduled"


def test_a_slot_dated_before_the_plan_was_made_is_not_planned():
    made = _ingest([{"theme": "Rainy runs", "platform": "twitter",
                     "scheduled_at": (NOW - timedelta(days=3)).isoformat()},
                    {"theme": "Track day", "platform": "twitter",
                     "scheduled_at": (NOW + timedelta(days=3)).isoformat()}])
    assert [m["title"] for m in made] == ["Track day"]


# ── the publish tick ─────────────────────────────────────────────────────────────

def test_the_tick_never_picks_up_a_scheduled_row_with_nothing_written():
    tick = MarketingTick.__new__(MarketingTick)
    past = (NOW - timedelta(hours=2)).isoformat()
    rows = [{"id": "empty", "platform": "twitter", "scheduled_at": past, "body": None},
            {"id": "blank", "platform": "twitter", "scheduled_at": past, "body": "   "},
            {"id": "real", "platform": "twitter", "scheduled_at": past, "body": "Rain is not a rest day."}]
    tick._calendar = SimpleNamespace(list_range=lambda *a, **k: rows)
    assert [r["id"] for r in tick._due_now("co", ["twitter"])] == ["real"]


# ── the approval backstop ────────────────────────────────────────────────────────

@pytest.mark.parametrize("copy", [HOLDING, "", "   "])
def test_a_single_post_that_is_not_a_post_raises_no_approval(copy):
    payload, why = ApprovalService._only_postable("social_post", {"post_copy": copy, "platform": "x"})
    assert payload is None and why


def test_a_week_card_keeps_its_posts_and_leaves_out_what_is_not_one():
    posts = [{"platform": "twitter", "post_copy": HOLDING},
             {"platform": "twitter", "post_copy": "Rain is not a rest day."},
             {"platform": "linkedin", "post_copy": ""}]
    payload, _ = ApprovalService._only_postable("social_campaign", {"posts": posts, "skipped": []})
    assert [p["post_copy"] for p in payload["posts"]] == ["Rain is not a rest day."]
    assert {s["reason"] for s in payload["skipped"]} == {"a holding reply, not a post", "no copy"}


def test_a_publish_card_for_empty_slots_is_not_raised():
    variants = [{"platform": "twitter", "post_copy": ""}, {"platform": "twitter", "post_copy": ""}]
    payload, why = ApprovalService._only_postable("multi_channel_post",
                                                  {"variants": variants, "post_copy": ""})
    assert payload is None and "no copy" in why


def test_other_approvals_pass_untouched():
    p = {"anything": 1}
    assert ApprovalService._only_postable("ad_campaign_launch", p) == (p, "")


def test_request_approval_writes_nothing_for_an_empty_card():
    svc = ApprovalService.__new__(ApprovalService)
    svc._approvals = SimpleNamespace(create=lambda *a, **k: pytest.fail("nothing to approve"))
    assert svc.request_approval("co", "Publish to twitter: x", "multi_channel_post",
                                {"variants": [{"platform": "twitter", "post_copy": ""}]}) is None


def test_the_card_title_counts_what_is_in_it(monkeypatch):
    seen = {}
    svc = ApprovalService.__new__(ApprovalService)
    svc._approvals = SimpleNamespace(create=lambda cid, title, *a, **k: seen.update(title=title) or None)
    monkeypatch.setattr("app.services.workflow.approval_sla_service.expiry_for", lambda t: None)
    svc.request_approval("co", "Approve all: Rain (2 posts)", "social_campaign",
                         {"posts": [{"platform": "twitter", "post_copy": HOLDING},
                                    {"platform": "twitter", "post_copy": "Rain is not a rest day."}]})
    assert seen["title"] == "Approve all: Rain (1 posts)"


# ── Quinn ────────────────────────────────────────────────────────────────────────

def _quinn():
    q = SocialMediaManager.__new__(SocialMediaManager)
    q.company_id, q.node, q._task = "co", {"name": "Quinn", "role": "social_media_manager"}, ""
    q.account_post_limits = lambda: {"twitter": 280, "linkedin": 3000}
    return q


def test_quinn_will_not_schedule_a_holding_reply():
    result, action = _quinn()._schedule_social_post({"platform": "twitter", "post_copy": HOLDING})
    assert action["type"] == "error" and result["error"] == _NOT_A_POST


def test_copy_written_outside_adapt_goes_through_every_check_adapted_copy_already_had():
    q = _quinn()
    ran = []
    q._posts_this_turn = [{"platform": "linkedin", "copy": "Already adapted."}]
    q.improve_before_showing = lambda c, **k: ran.append("critic") or c
    q.ground_social_urls = lambda posts, src: ran.append("urls") or posts
    q.humanize_social = lambda posts: ran.append("humanise") or posts
    q.ensure_publish_language = lambda posts, t: ran.append("language") or posts
    q.drop_invented_specifics = lambda posts: ran.append("figures") or []
    q.ensure_sourced = lambda posts, t: ran.append("claims") or []
    posts = [{"platform": "linkedin", "copy": "Already adapted."},
             {"platform": "twitter", "copy": "Written by the agent itself."}]
    notes = q._finish_written(posts, "Approvals")
    assert ran == ["critic", "urls", "humanise", "language", "figures", "claims"]   # once, for one post
    assert notes["over"] == []


def test_what_the_checks_changed_is_said_before_the_post():
    said = SocialMediaManager._what_changed({
        "removed": [{"removed": ["boosted leads by 35%"]}],
        "unsourced": [{"platform": "linkedin", "claims": ["48-hour reminder"]}],
        "trimmed": [{"platform": "twitter", "was": 296, "now": 271, "limit": 280}]})
    assert "boosted leads by 35%" in said and "48-hour reminder" in said and "296 -> 271" in said
    assert SocialMediaManager._what_changed({}) == ""


def test_a_scheduled_time_is_given_on_the_company_clock(monkeypatch):
    monkeypatch.setattr("app.services.company.company_clock.company_timezone",
                        lambda cid, company=None: "Asia/Kolkata")
    assert _quinn()._when_local("2026-11-23T10:00:00Z") == "Mon 23 Nov, 15:30 IST"


@pytest.mark.parametrize("line", [
    "I don't have a confirmed price I can quote here — I'll check and come back rather than guess.",
    "I don't have a confirmed price I can quote here - I'll check and come back rather than guess.",
    "I don\u2019t have a confirmed price I can quote here \u2013 I\u2019ll check and come back rather than guess.",
    "I  don't have a confirmed price I can quote here—I'll check and come back.",
])
def test_a_holding_line_is_caught_however_its_dash_and_apostrophe_came_out(line):
    from app.agents.marketing.reply_claims import is_holding_line
    assert is_holding_line(line)


def test_a_real_post_with_a_dash_is_not_a_holding_line():
    from app.agents.marketing.reply_claims import is_holding_line
    assert not is_holding_line("Rain is not a rest day - our waterproof trainers keep the miles coming.")


# ── layout and count ─────────────────────────────────────────────────────────────

BLOCK = ("If you are nervous about AI sending messages you have not cleared, every send waits for "
         "you. Every approval and rejection is kept for the next draft. You keep control of tone "
         "while the drafting is done for you. The result is a team that stays aligned with you. "
         "What safeguards do you have in place today?")


def test_a_linkedin_block_becomes_short_paragraphs_with_the_hook_alone():
    from app.agents.marketing.social_copy import paragraphed
    paras = paragraphed(BLOCK).split("\n\n")
    assert paras[0].startswith("If you are nervous") and paras[0].endswith("waits for you.")
    assert paras[-1] == "What safeguards do you have in place today?"
    assert all(p.count(". ") <= 1 for p in paras)                  # two sentences at most


@pytest.mark.parametrize("text", ["Short post. Two lines.", "Already\n\nlaid out by the writer. " * 20])
def test_short_or_already_laid_out_copy_is_left_alone(text):
    from app.agents.marketing.social_copy import paragraphed
    assert paragraphed(text) == text.strip()


def test_only_linkedin_is_laid_out():
    posts = [{"platform": "linkedin", "copy": BLOCK}, {"platform": "twitter", "copy": BLOCK}]
    SocialMediaManager.fill_post_fields(posts)
    assert "\n\n" in posts[0]["copy"] and "\n" not in posts[1]["copy"]


def test_one_post_asked_for_is_one_post_given_per_platform(monkeypatch):
    q = _quinn()
    q._task = "Write one LinkedIn post and one X post about approvals."
    drafted = [{"platform": "linkedin", "copy": "First LinkedIn take."},
               {"platform": "linkedin", "copy": "Second LinkedIn take."},
               {"platform": "twitter", "copy": "First tweet."},
               {"platform": "twitter", "copy": "Second tweet."}]
    q._llm_json_ctx = lambda *a, **k: {"posts": [dict(p) for p in drafted]}
    same = lambda posts, *a, **k: posts
    for name in ("ensure_social_platforms", "differentiate_social_posts", "ground_social_urls", "grow_thin",
                 "humanize_social", "dedupe_within_platform", "_improve_copy_fields", "edit_social_set",
                 "strip_social_dashes", "ensure_publish_language"):
        setattr(q, name, same)
    q.social_shape_brief = lambda **k: ""
    q._recent_openings = lambda: []
    q.post_targets = lambda n=None: {}
    q._task_targets_foreign_site = lambda: False
    q.brief_rules_out_announcement = lambda t: False
    q.drop_invented_specifics = lambda posts: []
    q.ensure_sourced = lambda posts, t: []
    q._store_drafts = lambda t, posts: None
    q._publish_table = q._auto_save = lambda *a, **k: None
    q.provider_connected = lambda p: True
    q._remaining_image_count = lambda: 0
    q._picture_for_the_set = lambda t, posts: False
    monkeypatch.setattr("app.agents.language_pref.publish_language_instruction", lambda *a: "")
    result, _ = q._adapt_posts_for_platforms({"source_topic": "approvals", "platforms": ["linkedin", "twitter"]})
    kept = [p["copy"] for p in q._posts_this_turn]
    assert kept == ["First LinkedIn take.", "First tweet."]


@pytest.mark.parametrize("comes_back,kept", [("x" * 592, "short"), ("y" * 240, "grown")])
def test_a_post_grown_past_its_band_keeps_the_original(comes_back, kept):
    q = _quinn()
    asked = []
    q._llm_json_ctx = lambda prompt, **k: asked.append(prompt) or {"copy": comes_back}
    post = {"platform": "twitter", "copy": "Rain is not a rest day. " * 6}
    out = q.grow_post(dict(post), 200, topic="rain", most=260)
    assert "at least 200 and at most 260" in asked[0]
    assert (out["copy"] == post["copy"]) is (kept == "short")


def test_the_claim_sources_and_the_copy_spell_a_name_the_same_way(monkeypatch):
    q = _quinn()
    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository.get_company",
                        lambda self, cid: {"description": "Stay dry with GORE\u2011TEX\u00a0technology."})
    q._brand_profile_block = lambda: ""
    monkeypatch.setattr("app.services.content.founder_voice.as_source", lambda cid: "")
    src = q.claim_sources()
    assert "GORE-TEX technology" in src and "\u2011" not in src and "\u00a0" not in src
    seen = {}
    q.claim_sources = lambda: src
    q.unsourced_claims = lambda text: seen.update(text=text) or []
    q.strip_unsourced([{"platform": "twitter", "copy": "Stay dry: GORE\u2011TEX keeps water out of every stride."}])
    assert "GORE-TEX" in seen["text"]
