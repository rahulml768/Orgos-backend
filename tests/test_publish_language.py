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
