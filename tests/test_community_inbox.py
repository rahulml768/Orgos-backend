"""Sprout: the founder sees an inbox (safe / escalate / ignore), not a count."""
from app.agents.marketing.community_inbox import (
    community_inbox_card_from_actions, harvest_community_inbox, inbox_from_sweep,
)


SOURCES = "Agentra staffs departments with AI employees. LinkedIn and Instagram are channels."


def test_safe_waiting_lands_in_safe_not_posted():
    inbox = inbox_from_sweep({
        "waiting": [{
            "platform": "instagram", "safe": True,
            "comment": "love this", "reply": "Thank you!",
        }],
        "not_connected": ["linkedin"],
    }, sources=SOURCES)
    assert len(inbox["safe"]) == 1
    assert inbox["safe"][0]["posted"] is False
    assert inbox["escalate"] == []
    assert "linkedin" in inbox["not_connected"]


def test_complaint_escalates_with_its_draft():
    inbox = inbox_from_sweep({
        "waiting": [{
            "platform": "instagram", "safe": False,
            "comment": "you charged me twice",
            "reply": "Sorry — can you DM us?",
            "reason": "complaint",
        }],
    }, sources=SOURCES)
    assert inbox["safe"] == []
    assert len(inbox["escalate"]) == 1
    assert "twice" in inbox["escalate"][0]["comment"]
    assert inbox["escalate"][0]["reply"]


def test_spam_and_no_reply_are_not_dropped():
    inbox = inbox_from_sweep({
        "spam": [{"platform": "instagram", "comment": "buy followers cheap",
                  "tags": ["spam"]}],
        "ignored": [{"platform": "instagram", "comment": "nice weather today",
                     "reply": ""}],
    }, sources=SOURCES)
    texts = [r["comment"] for r in inbox["ignore"]]
    assert any("followers" in t for t in texts)
    assert any("weather" in t for t in texts)


def test_unsourced_slack_yes_is_gated_in_the_inbox():
    inbox = inbox_from_sweep({
        "waiting": [{
            "platform": "instagram", "safe": False,
            "comment": "do you integrate with Slack?",
            "reply": "Yes we integrate with Slack via OAuth.",
        }],
    }, sources=SOURCES)
    draft = inbox["escalate"][0]["reply"].lower()
    assert "oauth" not in draft
    assert inbox["escalate"][0]["needs_human_check"] is True


def test_pending_on_file_fills_an_empty_live_sweep():
    inbox = inbox_from_sweep(
        {"not_connected": ["instagram", "linkedin"]},
        sources=SOURCES,
        pending=[{
            "platform": "instagram", "text": "what's the price?",
            "reply": "I'll check and come back.", "tags": ["question"],
        }],
    )
    assert inbox["safe"] == []
    assert len(inbox["escalate"]) == 1
    assert inbox["escalate"][0]["on_file"] is True
    assert "instagram" in inbox["not_connected"]


def test_harvest_keeps_empty_buckets_so_the_card_can_be_honest():
    result = {
        "actions": [{
            "type": "community_sweep",
            "community_inbox": {
                "safe": [], "escalate": [], "ignore": [],
                "not_connected": ["instagram", "linkedin"],
            },
        }],
    }
    inbox = harvest_community_inbox(result)
    assert inbox is not None
    assert inbox["not_connected"] == ["instagram", "linkedin"]
    card = community_inbox_card_from_actions([{
        "type": "department_delegated",
        "community_inbox": inbox,
    }])
    assert card
    assert "Safe (0)" in card
    assert "instagram" in card.lower() or "linkedin" in card.lower()


def test_dms_land_in_the_same_inbox_as_comments():
    from app.agents.marketing.community_inbox import combine_comment_and_dm_sweeps

    out = combine_comment_and_dm_sweeps(
        {"waiting": [{"platform": "linkedin", "comment": "great post",
                      "reply": "Thanks!", "safe": True}],
         "not_connected": ["facebook"]},
        {"waiting": [{"platform": "instagram", "text": "price? rahul@x.com",
                      "reply": "I'll check.", "safe": False}],
         "not_connected": ["instagram"]},
    )
    inbox = inbox_from_sweep(out, sources=SOURCES)
    assert any(r.get("kind") == "comment" for r in inbox["safe"])
    assert any(r.get("kind") == "dm" for r in inbox["escalate"])
    assert "facebook" in inbox["not_connected"]
    assert "instagram" in inbox["not_connected"]


def test_already_posted_safe_is_marked_posted():
    inbox = inbox_from_sweep({
        "replied": [{
            "platform": "instagram", "safe": True,
            "comment": "love it", "reply": "Thank you!",
        }],
    }, sources=SOURCES)
    assert inbox["safe"][0]["posted"] is True
