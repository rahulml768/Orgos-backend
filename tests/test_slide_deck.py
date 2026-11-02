"""Slides are laid out, not drawn: every layout renders with real text, in the company's colours."""

import io

import pytest
from PIL import Image

from app.services.content import brand_canvas, slide_deck as sd
from app.services.content.colour import contrast_ratio


@pytest.fixture(autouse=True)
def no_font_download(monkeypatch):
    monkeypatch.setattr(brand_canvas, "font_file", lambda *args, **kwargs: None)


AGENTRA = [{"hex": "#fdf3ec", "use": "background"}, {"hex": "#1d1a2b", "use": "text"},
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
    t = sd.make_theme(AGENTRA, "DM Sans")
    assert (t.ground, t.ink, t.accent, t.accent2) == ("#fdf3ec", "#1d1a2b", "#fe6a3d", "#5b3cf5")
    assert t.font == "DM Sans"
    unreadable = sd.make_theme([{"hex": "#ffffff", "use": "background"},
                                {"hex": "#f0f0f0", "use": "text"},
                                {"hex": "#fefefe", "use": "accent"}])
    assert contrast_ratio(unreadable.ink, unreadable.ground) >= 7
    assert unreadable.accent != "#fefefe"


def test_every_layout_renders_a_full_slide_and_an_editable_pptx():
    from pptx import Presentation

    deck = sd.build_deck("c", EVERY_LAYOUT, title="Deck", theme=sd.make_theme(AGENTRA))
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
    ops = sd.layout_ops(sd.clean(long), sd.make_theme(AGENTRA), n=2, total=3, deck_title="D")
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
    ({"layout": "mindmap", "headline": "x"}, "not one of"),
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
    t = sd.make_theme(AGENTRA)
    font = sd._font(t, 40, 600)
    out = sd._drawable("AI\u2011driven \ue000 sign\u202fin", t, 600)
    assert all(c.isascii() or sd._has_glyph(font, c) for c in out)
    assert "\ue000" not in out and out.startswith("AI") and "driven" in out
    assert sd._drawable("plain ascii stays", t, 600) == "plain ascii stays"


# ── pictures, galleries, charts ──────────────────────────────────────────────

def _pics(n=3):
    return {f"p{i}": Image.new("RGBA", (400, 300), "#5b3cf5") for i in range(1, n + 1)}


WITH_PICTURES = [
    {"layout": "picture", "headline": "Alex", "picture": "p1", "points": ["Routes each request"]},
    {"layout": "gallery", "headline": "Team", "items": [
        {"picture": "p1", "name": "Dana", "detail": "Director"},
        {"picture": "p2", "name": "Casey", "detail": "Writes emails"}]},
    {"layout": "chart", "headline": "Outreach", "bars": [
        {"label": "Emails sent", "value": "7"}, {"label": "Replies", "value": "0"}]},
]


def test_picture_gallery_and_chart_render_and_carry_real_pictures_into_the_pptx():
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    pics = _pics()
    slides = [sd.clean(s) for s in WITH_PICTURES]
    assert all(sd.problems(s, pics) == [] for s in slides)
    deck = sd.build_deck("c", slides, title="Deck", theme=sd.make_theme(AGENTRA), pictures=pics)
    prs = Presentation(io.BytesIO(deck["pptx"]))
    counts = [sum(sh.shape_type == MSO_SHAPE_TYPE.PICTURE for sh in s.shapes) for s in prs.slides]
    assert counts == [1, 2, 0]
    with Image.open(io.BytesIO(deck["pngs"][0])) as slide:
        assert (91, 60, 245) in {c for _, c in slide.convert("RGB").getcolors(1 << 20)}
    assert deck["captions"][1].endswith("Dana: Director\nCasey: Writes emails")
    assert deck["captions"][2].endswith("Emails sent: 7\nReplies: 0")


def test_a_picture_is_placed_whole_or_cropped_to_fill_never_stretched():
    wide = Image.new("RGBA", (800, 400), "#112233")
    whole = sd.picture((100, 100, 400, 400), wide)                        # contain
    assert whole["box"] == (100, 200, 400, 200)                           # ratio kept, centred
    filled = sd.picture((100, 100, 400, 400), wide, shape="circle", fit_to="cover")
    assert filled["box"] == (100, 100, 400, 400)
    with Image.open(io.BytesIO(filled["png"])) as png:
        assert png.size == (400, 400)
        assert png.getpixel((2, 2))[3] == 0 and png.getpixel((200, 200))[3] == 255   # round


def test_logo_sits_on_the_title_and_footers_but_not_on_the_accent_slide():
    logo = Image.new("RGBA", (96, 96), "#fe6a3d")
    t = sd.make_theme(AGENTRA)

    def marks(slide):
        ops = sd.layout_ops(sd.clean(slide), t, n=1, total=3, deck_title="D", logo=logo)
        return [op for op in ops if op["kind"] == "image"]

    assert len(marks(EVERY_LAYOUT[0])) == 1 and marks(EVERY_LAYOUT[0])[0]["box"][0] == sd.M
    assert len(marks(EVERY_LAYOUT[2])) == 1
    assert marks(EVERY_LAYOUT[1]) == [] and marks(EVERY_LAYOUT[-1]) == []


def test_a_zero_is_an_empty_track_and_a_value_is_shown_as_written():
    t = sd.make_theme(AGENTRA)
    slide = sd.clean({"layout": "chart", "headline": "Outreach", "bars": [
        {"label": "Sent", "value": "1,240"}, {"label": "Replies", "value": "0"},
        {"label": "Rate", "value": "not known"}]})
    assert [b["value"] for b in slide["bars"]] == ["1,240", "0"]          # no number, no bar
    ops = sd.layout_ops(slide, t, n=2, total=3, deck_title="D")
    filled = [op for op in ops if op["kind"] == "rect" and op["fill"] in (t.accent, t.accent2)
              and op["box"][3] > 20]
    assert len(filled) == 1                                               # only the 1,240 bar
    assert any(op["kind"] == "text" and op["paras"] == ["1,240"] for op in ops)


@pytest.mark.parametrize("slide,problem", [
    ({"layout": "picture", "headline": "x", "picture": "p9", "points": ["a"]}, "not one of the listed"),
    ({"layout": "picture", "headline": "x", "picture": "p1"}, "at least 1 point"),
    ({"layout": "gallery", "headline": "x", "items": [{"picture": "p1", "name": "A"}]}, "at least 2 items"),
    ({"layout": "gallery", "headline": "x", "items": [{"picture": "p1", "name": "A"},
                                                      {"picture": "p2", "name": "B"},
                                                      {"picture": "p7", "name": "C"}]},
     "every gallery item"),
    ({"layout": "chart", "headline": "x", "bars": [{"label": "a", "value": "3"}]}, "at least 2 bars"),
])
def test_problems_with_pictures_and_charts(slide, problem):
    assert any(problem in p for p in sd.problems(sd.clean(slide), _pics()))


def test_a_picture_slide_without_its_picture_settles_to_its_own_words():
    slide = sd.settle(sd.clean(WITH_PICTURES[1]), {})                     # the site had none
    assert slide["layout"] == "bullets"
    assert slide["points"] == ["Dana: Director", "Casey: Writes emails"]


def test_a_wide_banner_cannot_sit_in_a_gallery_and_the_faces_keep_theirs():
    pics = {"p1": Image.new("RGBA", (600, 600), "#5b3cf5"),
            "p2": Image.new("RGBA", (600, 600), "#5b3cf5"),
            "p3": Image.new("RGBA", (1200, 630), "#000000")}          # the site banner
    slide = sd.clean({"layout": "gallery", "headline": "Team", "items": [
        {"picture": "p1", "name": "Dana", "detail": "Director"},
        {"picture": "p2", "name": "Casey", "detail": "Outreach"},
        {"picture": "p3", "name": "Site Banner", "detail": "Brand visual"}]})
    found = sd.problems(slide, pics)
    assert any("p3 is a wide banner" in f for f in found)
    kept = sd.settle(slide, pics)
    assert kept["layout"] == "gallery"
    assert [x["name"] for x in kept["items"]] == ["Dana", "Casey"]
    # the banner is still a picture: it can stand beside points on a slide of its own
    assert sd.problems(sd.clean({"layout": "picture", "headline": "Us", "picture": "p3",
                                 "points": ["You own the vision"]}), pics) == []


def test_a_script_the_brand_font_cannot_draw_names_the_noto_family_that_can():
    t = sd.make_theme(AGENTRA)
    assert sd._script_family("Plain English, with an e-acute: caf\u00e9", t) is None
    assert sd._script_family("Agentra \u0915\u094d\u092f\u093e \u0939\u0948?", t) == "Noto Sans Devanagari"
    assert sd._script_family("\u0645\u0631\u062d\u0628\u0627", t) == "Noto Sans Arabic"
    assert sd._script_family("\u65e5\u672c", t) == "Noto Sans SC"
    assert sd._script_family("\u3053\u3093\u306b\u3061\u306f", t) == "Noto Sans JP"


def test_offline_the_deck_keeps_the_brand_font_rather_than_a_name_it_cannot_load():
    # font_file is stubbed out in these tests, so the Noto family cannot be fetched: the
    # deck is still built, in the theme it was given.
    hindi = [{"layout": "bullets", "headline": "\u0915\u094d\u092f\u093e \u0939\u0948",
              "points": ["\u090f\u0915", "\u0926\u094b"]}]
    deck = sd.build_deck("c", [sd.clean(s) for s in hindi], title="Deck", theme=sd.make_theme(AGENTRA))
    assert deck["theme"].font == "Inter" and len(deck["pngs"]) == 1
