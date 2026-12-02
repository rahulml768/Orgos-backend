"""News is set as a page, not painted by an image model.

The drawn transition card said the old project had become the new one, pointed an arrow
from nothing and carried a button nobody can press. These pin the coded card: the words'
shape, that only the founder's addresses and figures reach it, that every string is set
as text, and that a failed card still falls back to the drawn canvas.
"""
from types import SimpleNamespace

import app.services.content.canvas_designer as cd
import app.services.content.coded_card as cc
import app.services.content.designed_page as dp


def _words(**change):
    base = {"before": {"name": "Old Project", "what": "our earlier project",
                       "now_at": "oldproject.com", "label": "Has moved"},
            "after": {"name": "Our Co", "what": "growth teams for small shops",
                      "at": "ourco.example", "label": "Now on this page"}}
    for side, over in change.items():
        base[side] = {**base[side], **over}
    return {"eyebrow": "Update", "headline": "Same page. New Our Co.", "accent": "New Our Co.",
            "sub": "Old Project has moved to oldproject.com.", "change": base}


def test_a_change_becomes_two_panels_old_then_ours():
    panels = cc.panels_of(_words())
    assert [p["name"] for p in panels] == ["Old Project", "Our Co"]
    assert panels[0]["address"] == "oldproject.com" and panels[1]["ours_now"] is True


def test_news_that_is_not_a_change_has_no_panels():
    assert cc.panels_of({"headline": "We hired", "change": None}) == []


def test_a_panel_named_by_its_address_is_sent_back():
    bad = cc.word_problems(_words(before={"name": "oldproject.com"}))
    assert any("web address" in b for b in bad)


def test_the_same_thing_on_both_sides_is_sent_back():
    bad = cc.word_problems(_words(after={"name": "Old Project"}))
    assert any("same thing" in b for b in bad)


def test_both_sides_at_one_address_is_sent_back():
    # The routing model put the new product at the old project's new address.
    bad = cc.word_problems(_words(after={"at": "oldproject.com"}))
    assert any("same address" in b for b in bad)


def test_an_address_as_a_label_falls_back_to_a_plain_label():
    panels = cc.panels_of(_words(before={"label": "left oldproject.com"}))
    assert panels[0]["label"] == "Before"


def test_good_words_pass():
    assert cc.word_problems(_words()) == []


def test_only_the_founders_addresses_and_figures_reach_the_card():
    said = "our old thing is now at https://oldproject.com and the page is ourco.example"
    assert cc.unsourced_on_card(["oldproject.com", "ourco.example"], said) == []
    bad = cc.unsourced_on_card(["app.ourco.example", "Up 40% this year"], said)
    assert any("app.ourco.example" in b for b in bad)
    assert any("40" in b for b in bad)


def test_every_string_is_set_as_text_never_markup():
    words = _words(after={"what": "<img src=x onerror=alert(1)>"})
    page = cc.build_html(words, company="Our Co", logo_uri="data:image/png;base64,AA",
                         palette=["#ffffff", "#fbf5f1", "#282828", "#a384ee", "#de93ea"],
                         w=1200, h=675)
    assert "<img src=x" not in page and "&lt;img src=x" in page
    assert "<script" not in page


def test_no_element_may_bleed_off_the_frame():
    # The type-fit scales the whole body to whatever sticks out; a glow off the corner
    # shrank the card into three quarters of the image.
    page = cc.build_html(_words(), company="Our Co", logo_uri="data:,", palette=[],
                         w=1200, h=675)
    assert "class=\"glow" not in page and "right:-" not in page and "bottom:-" not in page


def test_colours_come_from_the_brand_palette():
    t = cc.tokens(["#ffffff", "#fbf5f1", "#f6ebf9", "#282828", "#a384ee", "#994cd0", "#de93ea"])
    assert t["dark"] is False and t["ink"] == "#282828"
    assert t["a1"] in {"#a384ee", "#994cd0", "#de93ea"}


def test_a_dark_brand_gets_a_dark_card():
    t = cc.tokens(["#0b0b12", "#16161f", "#f5f5f7", "#5b8cff"])
    assert t["dark"] is True and t["ink"] == "#f5f5f7"


def test_news_is_set_first_and_returned_when_it_passes(monkeypatch):
    monkeypatch.setattr("app.core.config.GEMINI_API_KEY", "k", raising=False)
    monkeypatch.setattr(dp, "design_page", lambda agent, **k: {})
    monkeypatch.setattr(cc, "design_card", lambda agent, **k: {
        "success": True, "qa_pass": True, "asset_id": "a1", "art_direction": "coded-card"})
    agent = SimpleNamespace(_brand_logo_path=lambda: "logo.png", company_id="c")
    out = cd.design(agent, headline="h", content="c", platform="twitter", news=True)
    assert out["art_direction"] == "coded-card"


def test_a_card_that_fails_falls_back_to_the_drawn_canvas(monkeypatch):
    monkeypatch.setattr("app.core.config.GEMINI_API_KEY", "k", raising=False)
    monkeypatch.setattr(dp, "design_page", lambda agent, **k: {"success": False})
    monkeypatch.setattr(cc, "design_card", lambda agent, **k: {"success": False})
    reached = []
    monkeypatch.setattr(cd, "_taste", lambda company_id: "")
    monkeypatch.setattr(cd, "site_section_labels", lambda agent: reached.append(1) or [])
    agent = SimpleNamespace(_brand_logo_path=lambda: "logo.png", company_id="c",
                            _llm_json_ctx=lambda *a, **k: {})
    assert cd.design(agent, headline="h", content="c", platform="twitter", news=True) == {}
    assert reached, "the drawn canvas was not tried"


def test_not_news_never_sets_a_card(monkeypatch):
    monkeypatch.setattr("app.core.config.GEMINI_API_KEY", "k", raising=False)
    monkeypatch.setattr(dp, "design_page", lambda agent, **k: (_ for _ in ()).throw(
        AssertionError("designed a page for a post that is not news")))
    monkeypatch.setattr(cc, "design_card", lambda agent, **k: (_ for _ in ()).throw(
        AssertionError("set a card for a post that is not news")))
    agent = SimpleNamespace(_brand_logo_path=lambda: "logo.png", company_id="c",
                            _llm_json_ctx=lambda *a, **k: {})
    monkeypatch.setattr(cd, "site_section_labels", lambda agent: [])
    monkeypatch.setattr(cd, "_taste", lambda company_id: "")
    assert cd.design(agent, headline="h", content="c", platform="twitter", news=False) == {}


def test_the_intended_lines_are_not_flagged_as_other_text(monkeypatch, tmp_path):
    img = tmp_path / "c.png"
    img.write_bytes(b"\x89PNG....")
    monkeypatch.setattr("app.core.vision.describe_image", lambda *a, **k: "{}")
    blob = {"texts_seen": ["Same page.", "oldproject.com"], "misspelled_or_garbled": [],
            "bad_extra_text": ["oldproject.com"], "logo_ok": True, "logo_top_right": True,
            "finish": "ready"}
    agent = SimpleNamespace(_json_blob=lambda raw: blob, _company_name=lambda: "Our Co")
    strict = cd._check(agent, str(img), ["Same page.", "oldproject.com"], "Same page.")
    trusted = cd._check(agent, str(img), ["Same page.", "oldproject.com"], "Same page.",
                        trusted_texts=True)
    assert strict["pass"] is False and trusted["pass"] is True


# ── An introduction is a card too: what the company does, in the post's words ────────────

def test_an_introduction_becomes_two_or_three_tiles():
    words = {"headline": "Meet Our Co", "change": None,
             "points": [{"title": "Growth teams on call", "line": "marketing, sales and reporting"},
                        {"title": "You approve everything", "line": ""}, "Works from your site"]}
    pts = cc.points_of(words)
    assert [p["title"] for p in pts] == ["Growth teams on call", "You approve everything",
                                         "Works from your site"]
    page = cc.build_html(words, company="Our Co", logo_uri="data:,", palette=[], w=1200, h=675)
    assert page.count('class="tile pt') == 3 and "Growth teams on call" in page


def test_one_point_is_not_a_row():
    assert cc.points_of({"points": [{"title": "Only one"}]}) == []


def test_a_change_never_shows_points():
    words = {**_words(), "points": [{"title": "a"}, {"title": "b"}]}
    page = cc.build_html(words, company="Our Co", logo_uri="data:,", palette=[], w=1200, h=675)
    assert 'class="tile pt' not in page


def _quinn(intent):
    from app.agents.marketing.social_media_manager import SocialMediaManager
    q = SocialMediaManager.__new__(SocialMediaManager)
    q._intent = intent
    return q


def test_an_introduction_asks_for_a_card():
    assert _quinn({"introduce": True, "news": False})._founder_card_led() is True
    assert _quinn({"news": True})._founder_card_led() is True


def test_an_ordinary_post_keeps_the_drawn_picture():
    assert _quinn({"introduce": False, "news": False})._founder_card_led() is False
    assert _quinn({})._founder_card_led() is False


def test_the_designer_hears_it_even_before_the_post_is_written():
    q = _quinn({"introduce": True})
    assert q._card_led() is True and not getattr(q, "_announcing", False)


def test_tile_numbers_are_decoration_not_figures():
    # Written as text, "01 02 03" were read back as figures nobody gave and the card was refused.
    words = {"headline": "Meet Our Co", "points": [{"title": "One thing"}, {"title": "Another"}]}
    page = cc.build_html(words, company="Our Co", logo_uri="data:,", palette=[], w=1200, h=675)
    assert ">01<" not in page and 'data-n="01"' in page


# ── Designed from scratch first: thought through, then checked like the card ─────────────

def test_a_designed_page_comes_before_the_set_card(monkeypatch):
    monkeypatch.setattr("app.core.config.GEMINI_API_KEY", "k", raising=False)
    monkeypatch.setattr(dp, "design_page", lambda agent, **k: {
        "success": True, "qa_pass": True, "asset_id": "p1", "art_direction": "designed-page"})
    monkeypatch.setattr(cc, "design_card", lambda agent, **k: (_ for _ in ()).throw(
        AssertionError("set a card when the designed page passed")))
    agent = SimpleNamespace(_brand_logo_path=lambda: "logo.png", company_id="c")
    out = cd.design(agent, headline="h", content="c", platform="twitter", news=True)
    assert out["art_direction"] == "designed-page"


def test_a_failed_design_falls_to_the_set_card(monkeypatch):
    monkeypatch.setattr("app.core.config.GEMINI_API_KEY", "k", raising=False)
    monkeypatch.setattr(dp, "design_page", lambda agent, **k: {"success": False})
    monkeypatch.setattr(cc, "design_card", lambda agent, **k: {
        "success": True, "qa_pass": True, "asset_id": "c1", "art_direction": "coded-card"})
    agent = SimpleNamespace(_brand_logo_path=lambda: "logo.png", company_id="c")
    out = cd.design(agent, headline="h", content="c", platform="twitter", news=True)
    assert out["art_direction"] == "coded-card"


def test_a_designed_page_cannot_run_anything():
    raw = ("```html\n<!-- idea: a flow -->\n<!doctype html><html><head>"
           "<link href=\"https://fonts.googleapis.com/css2?family=Inter\" rel=stylesheet>"
           "<link rel=stylesheet href=\"https://evil.example/x.css\">"
           "<script>fetch('https://evil.example')</script></head>"
           "<body onload=\"x()\"><iframe src=\"https://evil.example\"></iframe>"
           "<a href=\"javascript:x()\">a</a><img src=\"{LOGO}\"></body></html>\n```")
    html, idea = dp.clean_html(raw)
    assert idea == "a flow"
    assert "<script" not in html and "onload" not in html and "<iframe" not in html
    assert "evil.example/x.css" not in html and "fonts.googleapis.com" in html
    assert "javascript:" not in html and "{LOGO}" in html


def test_a_designer_may_place_the_logo_anywhere(monkeypatch, tmp_path):
    img = tmp_path / "c.png"
    img.write_bytes(b"PNG-bytes")
    monkeypatch.setattr("app.core.vision.describe_image", lambda *a, **k: "{}")
    blob = {"texts_seen": ["Meet us"], "misspelled_or_garbled": [], "bad_extra_text": [],
            "logo_ok": True, "logo_top_right": False, "finish": "small_flaw",
            "issues": ["Logo is placed in the top left instead of the top right"]}
    agent = SimpleNamespace(_json_blob=lambda raw: blob, _company_name=lambda: "Our Co")
    drawn = cd._check(agent, str(img), ["Meet us"], "Meet us")
    designed = cd._check(agent, str(img), ["Meet us"], "Meet us", logo_corner=False)
    assert drawn["pass"] is False
    assert designed["pass"] is True and not designed["flaws"]


# ── The site's own look: its ground and its typefaces, not the designer's habit ──────────

def test_the_live_pages_colours_are_read_as_hex():
    assert cd._hex("rgb(250, 246, 239)") == "#faf6ef"
    assert cd._hex("rgba(0, 0, 0, 0)") == ""
    assert cd._hex("rgba(20, 20, 20, 0.9)") == "#141414"


def _image(tmp_path, rgb):
    from PIL import Image
    p = tmp_path / "x.png"
    Image.new("RGB", (240, 135), rgb).save(p)
    return p


def test_a_dark_image_for_a_light_site_is_sent_back(tmp_path):
    look = {"ground": "#faf6ef", "fonts": ["DM Sans"]}
    bad = dp._off_look(look, {"DM Sans": 200}, _image(tmp_path, (28, 24, 34)))
    assert any("ground is dark" in b for b in bad)


def test_a_face_the_site_never_uses_is_sent_back(tmp_path):
    look = {"ground": "#faf6ef", "fonts": ["DM Sans", "Inter Tight"]}
    bad = dp._off_look(look, {"Plus Jakarta Sans": 300, "DM Sans": 20},
                       _image(tmp_path, (250, 246, 239)))
    assert any("Plus Jakarta Sans" in b for b in bad)


def test_the_sites_own_look_passes(tmp_path):
    look = {"ground": "#faf6ef", "fonts": ["DM Sans", "Inter Tight"]}
    assert dp._off_look(look, {"DM Sans": 200, "Inter Tight": 120},
                        _image(tmp_path, (250, 246, 239))) == []


def test_the_brand_kit_fills_in_what_the_page_could_not_say():
    agent = SimpleNamespace(_brand_surface=lambda: {"ground": "#101014", "ink": "#f5f5f7",
                                                    "font": "Geist"})
    look = dp._look(agent, lambda a: {})
    assert look["ground"] == "#101014" and look["fonts"] == ["Geist"]


def test_the_designer_is_told_the_look():
    text = dp._describe({"ground": "#faf6ef", "ink": "#141414", "accents": ["#c04fa8"],
                         "fonts": ["DM Sans", "Inter Tight"]}, ["#ffffff"])
    assert "#faf6ef" in text and "DM Sans" in text and "#c04fa8" in text
