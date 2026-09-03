"""SocialBee: recycle copy already on file. Empty library stays empty."""
from datetime import datetime, timedelta, timezone

from app.agents.marketing.evergreen import (
    classify, evergreen_card_from_actions, harvest_evergreen, items_from_calendar,
    pack_from_items,
)


NOW = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
LAUNCH = (
    "How to staff a department with AI employees — the playbook we used "
    "for founders who are tired of waiting on a hire."
)
PROMO = (
    "Launch offer: book a demo this week and see an AI employee on your team "
    "before you sign anything."
)


def test_classify_uses_the_copy_not_a_guess():
    assert classify(LAUNCH) == "Educational"
    assert classify(PROMO) == "Promotional"
    assert classify("A quiet note about our week.") == "Curated"


def test_empty_library_is_an_empty_card_not_invented_posts():
    pack = pack_from_items([], now=NOW)
    assert pack["empty"] is True
    assert pack["categories"] == []
    assert pack["post_count"] == 0
    card = evergreen_card_from_actions([{"type": "evergreen_recycle", "evergreen": pack}])
    assert card
    assert "[recycle]" not in card
    assert "[first_post]" not in card
    assert "no evergreen copy on file" in card.lower()


def test_cancelled_and_short_copy_never_enter_the_library():
    items = items_from_calendar([
        {"status": "cancelled", "body": LAUNCH, "platform": "linkedin"},
        {"status": "published", "title": "Hi", "body": "too short", "platform": "linkedin"},
        {"status": "draft", "title": "Untitled", "platform": "linkedin"},
    ])
    assert items == []


def test_recycle_vs_too_soon_vs_first_post():
    rested = NOW - timedelta(days=30)
    fresh = NOW - timedelta(days=5)
    pack = pack_from_items([
        {"copy": LAUNCH, "platform": "linkedin", "status": "published",
         "last_used": rested, "source": "calendar"},
        {"copy": PROMO, "platform": "linkedin", "status": "published",
         "last_used": fresh, "source": "calendar"},
        {"copy": "What do you think — would you hire an AI teammate this quarter "
                 "if the work was already scoped?",
         "platform": "instagram", "status": "draft", "last_used": None,
         "source": "memory", "needs_visual": True},
    ], now=NOW)
    kinds = {p["kind"] for cat in pack["categories"] for p in cat["posts"]}
    assert "recycle" in kinds
    assert "too_soon" in kinds
    assert "first_post" in kinds
    by_kind = {p["kind"]: p for cat in pack["categories"] for p in cat["posts"]}
    assert "playbook" in by_kind["recycle"]["copy"].lower()
    assert "demo" in by_kind["too_soon"]["copy"].lower()
    assert by_kind["first_post"]["needs_visual"] is True
    assert pack["empty"] is False


def test_harvest_finds_evergreen_on_the_action():
    pack = pack_from_items([], now=NOW)
    found = harvest_evergreen({
        "actions": [{"type": "evergreen_recycle", "evergreen": pack}],
    })
    assert found is not None
    assert found["empty"] is True


def test_pack_does_not_invent_copy():
    pack = pack_from_items([
        {"copy": LAUNCH, "platform": "linkedin", "status": "draft"},
    ], now=NOW)
    copies = [p["copy"] for cat in pack["categories"] for p in cat["posts"]]
    assert copies == [LAUNCH[:400]]
    assert all("invent" not in (c or "").lower() for c in copies)
