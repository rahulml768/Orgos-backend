"""A slide plan becomes designed slides and an editable PowerPoint, without new copy."""

import io

import pytest
from pptx import Presentation

from app.services.content import deck_builder as deck


def plan():
    return {"title": "Zavorik Q4 Plan", "slides": [
        {"layout": "title", "headline": "Zavorik runs marketing for small teams",
         "subtitle": "Q4 plan"},
        {"layout": "stats", "headline": "Proposed targets",
         "stats": [{"value": "50", "label": "Companies (proposed)"},
                   {"value": "3", "label": "Departments live"}]},
        {"layout": "comparison", "headline": "Where we differ",
         "columns": ["", "Zavorik", "Agency"],
         "rows": [["Who works", "AI departments", "Agency staff"]]},
        {"layout": "quote", "headline": "Operating rule",
         "quote": "Done means there is output to open.", "attribution": "Zavorik"},
        {"layout": "closing", "headline": "Approve the plan",
         "bullets": ["Confirm pilots"], "notes": "Ask for a decision this week."},
    ]}


def test_layout_without_its_fields_becomes_plain_bullets_not_padding():
    slide = deck.normalize_slide({"layout": "stats", "headline": "Numbers",
                                  "stats": [{"value": "9"}], "bullets": ["A real point"]}, 1)
    assert slide["layout"] == "bullets" and "stats" not in slide
    assert deck.normalize_slide({"layout": "made_up", "headline": "X"}, 2)["layout"] == "bullets"
    mismatched = deck.normalize_slide({"layout": "comparison", "headline": "T",
                                       "columns": ["A", "B"], "rows": [["only one"]]}, 3)
    assert mismatched["layout"] == "bullets"


def test_blank_row_label_header_keeps_the_table():
    slide = deck.normalize_deck(plan())["slides"][2]
    assert slide["layout"] == "comparison"
    assert slide["columns"] == ["", "Zavorik", "Agency"]


def test_body_is_required_except_on_covers_and_dividers():
    assert deck.has_body(deck.normalize_slide({"layout": "title", "headline": "Cover"}, 1))
    assert not deck.has_body(deck.normalize_slide({"headline": "Empty title only"}, 2))
    stats = deck.normalize_deck(plan())["slides"][1]
    assert "50 - Companies (proposed)" in deck.slide_text(stats)


def test_overlong_copy_is_trimmed_and_slide_count_capped():
    raw = {"slides": [{"headline": "word " * 60, "bullets": ["b " * 200]}] * 20}
    out = deck.normalize_deck(raw)
    assert len(out["slides"]) == 12
    assert len(out["slides"][0]["headline"]) <= 90
    assert len(out["slides"][0]["bullets"][0]) <= 160


def test_pptx_is_16_9_with_every_slide_its_copy_and_notes():
    clean = deck.normalize_deck(plan())
    prs = Presentation(io.BytesIO(deck.build_pptx(clean)))
    assert (prs.slide_width, prs.slide_height) == (12192000, 6858000)
    assert len(prs.slides) == 5
    texts = []
    for s in prs.slides:
        for shape in s.shapes:
            if shape.has_text_frame:
                texts.append(shape.text_frame.text)
            if shape.has_table:
                texts += [c.text for r in shape.table.rows for c in r.cells]
    joined = " ".join(texts)
    for expected in ("Zavorik runs marketing", "50", "AI departments",
                     "Done means there is output to open.", "Confirm pilots"):
        assert expected in joined
    assert prs.slides[4].notes_slide.notes_text_frame.text == "Ask for a decision this week."


def test_html_escapes_model_copy():
    slide = deck.normalize_slide({"headline": "<script>x</script>",
                                  "bullets": ["a & b", "<img src=x>"]}, 1)
    page = deck.slide_html(slide, {"title": "T", "slides": [slide]})
    assert "<script>" not in page and "<img" not in page
    assert "&lt;script&gt;" in page and "a &amp; b" in page


def test_every_layout_renders_to_a_real_png_when_a_browser_exists():
    from app.services.content.html_render import renderer_available

    if not renderer_available():
        pytest.skip("no browser in this environment")
    shots = deck.render_previews(deck.normalize_deck(plan()))
    assert shots and len(shots) == 5
    assert all(png.startswith(b"\x89PNG") and len(png) > 5000 for png in shots)
