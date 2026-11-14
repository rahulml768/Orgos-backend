"""An English publish must reject captions written in Devanagari letters."""
from app.agents.marketing.social_copy import SocialCopyMixin


def _w(task):
    w = SocialCopyMixin.__new__(SocialCopyMixin)
    w._task = task
    return w


def test_devanagari_caption_is_flagged_for_an_english_publish():
    bad = _w("Draft a LinkedIn post about SEO").posts_wrong_publish_language(
        [{"copy": "स्ट्रगलिंग तो इन्क्रीज ऑनलाइन विज़िबिलिटी? #SEO"}])
    assert len(bad) == 1


def test_english_caption_passes_and_a_hindi_ask_allows_devanagari():
    assert _w("Draft a post").posts_wrong_publish_language([{"copy": "Boost your search rankings."}]) == []
    assert _w("hindi mein post likho").posts_wrong_publish_language([{"copy": "नमस्ते दोस्तों"}]) == []


def test_the_social_brief_dates_the_day_and_forbids_ended_offers_and_respelled_names():
    from datetime import datetime
    w = SocialCopyMixin.__new__(SocialCopyMixin)
    w.social_channel_brief = lambda: ""
    w.rival_read = lambda: ""
    brief = w.social_shape_brief()
    assert f"{datetime.now():%d %B %Y}" in brief
    assert "before today has ended" in brief and "exactly as it is written" in brief
    assert "two things that were listed separately are two claims" in brief
