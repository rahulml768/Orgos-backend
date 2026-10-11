"""Slides are laid out, not drawn: every layout renders with real text, in the company's colours."""

import io

import pytest
from PIL import Image

from app.services.content import brand_canvas, slide_deck as sd
from app.services.content.colour import contrast_ratio


@pytest.fixture(autouse=True)
def no_font_download(monkeypatch):
    monkeypatch.setattr(brand_canvas, "font_file", lambda *args, **kwargs: None)


ZAVORIK = [{"hex": "#fdf3ec", "use": "background"}, {"hex": "#1d1a2b", "use": "text"},
           {"hex": "#fe6a3d", "use": "accent"}, {"hex": "#5b3cf5", "use": "accent"}]

EVERY_LAYOUT = [
    {"layout": "title", "kicker": "Q4", "headline": "Marketing plan", "subtitle": "Who buys first"},
    {"layout": "section", "headline": "How it works"},
    {"layout": "bullets", "headline": "Who we serve", "points": ["Founders", "Small teams"]},
    {"layout": "two_column", "headline": "Two teams",
     "left": {"heading": "Marketing", "points": ["Posts"]},
     "right": {"heading": "Sales", "points": ["Emails"]}},
    {"layout": "stats", "headline": "This week",
     "stats": [{"value": "31", "label": "companies found"}, {"value": "5", "label": "emails"}]},
    {"layout": "timeline", "headline": "Plan",
     "steps": [{"label": "Week 1", "detail": "Connect"}, {"label": "Week 2", "detail": "Post"},
               {"label": "Week 3", "detail": "Email"}]},
    {"layout": "quote", "headline": "Why", "quote": "One instruction, the team does the work.",
     "attribution": "How it works"},
    {"layout": "closing", "headline": "Next", "points": ["Approve the posts"]},
]


def test_theme_uses_the_companys_own_colours_and_keeps_text_readable():
    t = sd.make_theme(ZAVORIK, "DM Sans")
    assert (t.ground, t.ink, t.accent, t.accent2) == ("#fdf3ec", "#1d1a2b", "#fe6a3d", "#5b3cf5")
    assert t.font == "DM Sans"
    unreadable = sd.make_theme([{"hex": "#ffffff", "use": "background"},
                                {"hex": "#f0f0f0", "use": "text"},
                                {"hex": "#fefefe", "use": "accent"}])
    assert contrast_ratio(unreadable.ink, unreadable.ground) >= 7
    assert unreadable.accent != "#fefefe"


def test_every_layout_renders_a_full_slide_and_an_editable_pptx():
    from pptx import Presentation

    deck = sd.build_deck("c", EVERY_LAYOUT, title="Deck", theme=sd.make_theme(ZAVORIK))
    assert len(deck["pngs"]) == len(EVERY_LAYOUT)
    for png in deck["pngs"]:
        with Image.open(io.BytesIO(png)) as image:
            assert image.size == (1920, 1080)
            assert len(image.convert("RGB").getcolors(1 << 20)) > 2      # not a blank canvas
    prs = Presentation(io.BytesIO(deck["pptx"]))
    assert len(prs.slides) == len(EVERY_LAYOUT)
    text = " ".join(sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame)
    for word in ("Who we serve", "Marketing", "companies found", "Week 3",
                 "One instruction, the team does the work.", "Approve the posts"):
        assert word in text


def test_long_copy_is_shrunk_to_fit_its_box_not_cut():
    long = {"layout": "bullets", "headline": "A headline " * 6,
            "points": ["A point that runs on for a while " * 3] * 5}
    ops = sd.layout_ops(sd.clean(long), sd.make_theme(ZAVORIK), n=2, total=3, deck_title="D")
    body = next(op for op in ops if op.get("kind") == "text" and op.get("bullets"))
    assert body["size"] < 46
    assert all(p.strip() in body["paras"] for p in long["points"])


def test_clean_reads_what_a_planner_actually_sends():
    slide = sd.clean({"layout": "Two-Column", "headline": " Pair ",
                      "left": {"heading": "A", "points": "- one\n- two"},
                      "right": {"heading": "B", "bullets": ["three"]},
                      "steps": ["first", {"label": "second", "detail": "x"}],
                      "stats": [{"value": 5, "label": "x"}, {"label": "no value"}]})
    assert slide["layout"] == "two_column" and slide["headline"] == "Pair"
    assert slide["left"]["points"] == ["one", "two"] and slide["right"]["points"] == ["three"]
    assert slide["steps"] == [{"label": "first", "detail": ""}, {"label": "second", "detail": "x"}]
    assert slide["stats"] == [{"value": "5", "label": "x"}]


@pytest.mark.parametrize("slide,problem", [
    ({"layout": "chart", "headline": "x"}, "not one of"),
    ({"layout": "bullets", "headline": "x", "points": ["one"]}, "at least 2 points"),
    ({"layout": "stats", "headline": "x", "stats": [{"value": "1", "label": "a"}]}, "2 numbers"),
    ({"layout": "timeline", "headline": "x", "steps": ["a", "b"]}, "3 steps"),
    ({"layout": "two_column", "headline": "x", "left": {"heading": "A", "points": ["a"]}},
     "right column"),
    ({"layout": "quote", "headline": "x"}, "needs the quote"),
    ({"layout": "bullets", "points": ["a", "b"]}, "no headline"),
])
def test_problems_name_what_a_layout_is_missing(slide, problem):
    assert any(problem in p for p in sd.problems(sd.clean(slide)))


def test_every_layout_in_the_menu_passes_when_complete():
    assert all(sd.problems(sd.clean(s)) == [] for s in EVERY_LAYOUT)


def test_settle_keeps_the_slides_own_words():
    stats = sd.settle(sd.clean({"layout": "stats", "headline": "Where we are",
                                "stats": [{"value": "31", "label": "companies found"}]}))
    assert stats["layout"] == "bullets" and stats["points"] == ["31 companies found"]
    bare = sd.settle(sd.clean({"layout": "bullets", "headline": "Just a heading"}))
    assert bare["layout"] == "section"
    assert sd.settle(sd.clean({"layout": "bullets"})) is None


def test_characters_the_font_cannot_draw_never_reach_the_slide():
    t = sd.make_theme(ZAVORIK)
    font = sd._font(t, 40, 600)
    out = sd._drawable("AI\u2011driven \ue000 sign\u202fin", t, 600)
    assert all(c.isascii() or sd._has_glyph(font, c) for c in out)
    assert "\ue000" not in out and out.startswith("AI") and "driven" in out
    assert sd._drawable("plain ascii stays", t, 600) == "plain ascii stays"
