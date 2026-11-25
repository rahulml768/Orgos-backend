"""The Work list's one-line preview is words, not markdown."""

from app.services.company.workspace_service import _preview_text


def test_a_table_led_deliverable_previews_as_words():
    md = ('**Automation Flow - "Welcome Sequence"**\n'
          "| Step | Trigger | Delay |\n|------|---------|-------|\n| 1 | Signup | 0 |\n\n"
          "Elliot wrote three emails for new signups.")
    out = _preview_text({"deliverable": md}, None)
    assert out == 'Automation Flow - "Welcome Sequence" Elliot wrote three emails for new signups.'
    assert "|" not in out and "**" not in out


def test_headings_bullets_and_links_are_unwrapped():
    md = "## Keyword Map\n\n- **Home**: [Agentra](https://agentra.live) - AI employees"
    assert _preview_text({"deliverable": md}, None) == "Keyword Map Home: Agentra - AI employees"


def test_long_text_is_cut_and_description_is_the_fallback():
    assert _preview_text({"deliverable": "word " * 100}, None).endswith("…")
    assert _preview_text(None, "Plain description") == "Plain description"
