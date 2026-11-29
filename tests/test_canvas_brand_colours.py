"""The post graphic wears the brand's colours, puts the logo top-right, and prints no
address or placeholder nobody gave it.

A live Agentra post came back on a teal ground (the brand is cream, lavender and purple),
with the logo bottom-left, a made-up agentra.live/epost-form in the frame and a "[Name]"
placeholder. Words like "match the site" were not enough; the colours are now measured and
handed over as numbers, and the check holds the picture to them.
"""
from io import BytesIO

from PIL import Image

import app.services.content.canvas_designer as cd
from app.agents.marketing.creative_designer import CreativeDesigner


def _png(size, fill, patches=()):
    im = Image.new("RGBA", size, fill)
    for box, colour in patches:
        im.paste(Image.new("RGBA", (box[2] - box[0], box[3] - box[1]), colour), box[:2])
    buf = BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _rgb(hexs):
    return [tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) for h in hexs]


def _near(colour, target, tol=24):
    return sum(abs(a - b) for a, b in zip(colour, target)) <= tol


def test_the_ground_comes_from_the_site_and_the_accent_from_the_logo():
    # A calm site: almost all cream, a lavender band, dark type, and no accent worth the name.
    site = _png((400, 300), (250, 245, 240, 255), [
        ((0, 0, 400, 80), (248, 237, 248, 255)),
        ((20, 120, 220, 140), (16, 16, 16, 255)),
    ])
    # The logo: a purple mark on a transparent ground.
    logo = _png((100, 100), (0, 0, 0, 0), [((20, 20, 80, 80), (150, 95, 220, 255))])
    pal = _rgb(cd._palette(site, logo))
    assert _near(pal[0], (250, 245, 240)), "the background is the site's most used colour"
    assert any(_near(c, (248, 237, 248)) for c in pal), "the site's wash is kept"
    assert any(_near(c, (16, 16, 16)) for c in pal), "the site's type colour is kept"
    assert any(_near(c, (150, 95, 220)) for c in pal), "the logo's accent is kept"
    assert not any(_near(c, (0, 0, 0), 8) for c in pal), \
        "a transparent logo ground is not a brand colour"


def test_shades_are_folded_so_every_slot_is_a_different_colour():
    site = _png((300, 300), (255, 255, 255, 255), [((0, 0, 150, 300), (253, 253, 253, 255))])
    assert len(cd._palette(site)) == 1


def test_no_image_means_no_palette_not_a_crash():
    assert cd._palette(b"") == []
    assert cd._palette(b"not an image") == []


def test_the_draw_prompt_carries_the_numbers_the_top_right_logo_and_the_one_address():
    draw = cd._DRAW.format(platform="linkedin", company="Our Co", layout="x", section_note="",
                           texts="- a", palette="#faf5f0, #9969e3",
                           website_rule="\nThe only web addresses that may appear are ourco.example")
    assert "#faf5f0, #9969e3" in draw
    assert "TOP-RIGHT" in draw
    assert "The only web addresses that may appear are ourco.example" in draw


def test_the_site_address_is_written_the_way_people_type_it():
    agent = type("A", (), {"_company_website": lambda self: "https://www.ourco.example/"})()
    assert cd._site_address(agent) == "ourco.example"
    broken = type("A", (), {"_company_website": lambda self: None})()
    assert cd._site_address(broken) == ""


def _agent():
    return type("J", (), {"_company_name": lambda self: "Our Co",
                          "_json_blob": staticmethod(CreativeDesigner._json_blob)})()


def _seen(monkeypatch, verdict: str):
    asked = []
    monkeypatch.setattr("app.core.vision.describe_image",
                        lambda b64, q, **k: asked.append(q) or verdict)
    return asked


def test_a_wrong_corner_or_off_brand_colours_fail_the_check(monkeypatch, tmp_path):
    asked = _seen(monkeypatch,
                  '{"texts_seen": ["Plan less"], "misspelled_or_garbled": [], "bad_extra_text": [],'
                  ' "logo_ok": true, "logo_top_right": false, "colours_match": false,'
                  ' "polished": true, "issues": []}')
    img = tmp_path / "c.png"
    img.write_bytes(b"PNG")
    out = cd._check(_agent(), str(img), ["Plan less"], "Plan less",
                    palette=["#faf5f0", "#9969e3"], website="ourco.example")
    assert out["pass"] is False
    assert "top-right" in out["issues"]
    assert "background #faf5f0" in out["issues"] and "#9969e3" in out["issues"]
    assert "#faf5f0, #9969e3" in asked[0], "the reader is shown the palette it judges against"
    # The company's own app subdomain is on its own site; a path after the domain is invented.
    assert "not\n   ourco.example or one of its own subdomains" in asked[0]
    assert "anything after the domain" in asked[0]


def test_an_invented_address_or_placeholder_is_named_by_the_reader(monkeypatch, tmp_path):
    _seen(monkeypatch,
          '{"texts_seen": ["Plan less", "ourco.example/some-form", "Hello [Name]"],'
          ' "misspelled_or_garbled": [], "bad_extra_text": ["ourco.example/some-form", "[Name]"],'
          ' "logo_ok": true, "logo_top_right": true, "colours_match": true,'
          ' "polished": true, "issues": []}')
    img = tmp_path / "c.png"
    img.write_bytes(b"PNG")
    out = cd._check(_agent(), str(img), ["Plan less"], "Plan less",
                    palette=["#faf5f0"], website="ourco.example")
    assert out["pass"] is False
    assert "some-form" in out["issues"] and "[Name]" in out["issues"]


def test_without_a_measured_palette_colour_is_not_failed(monkeypatch, tmp_path):
    _seen(monkeypatch,
          '{"texts_seen": ["Plan less"], "misspelled_or_garbled": [], "bad_extra_text": [],'
          ' "logo_ok": true, "logo_top_right": true, "colours_match": false,'
          ' "polished": true, "issues": []}')
    img = tmp_path / "c.png"
    img.write_bytes(b"PNG")
    assert cd._check(_agent(), str(img), ["Plan less"], "Plan less")["pass"] is True
