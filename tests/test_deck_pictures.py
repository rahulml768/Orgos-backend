"""A deck's pictures are the company's own, read off its own site - or there are none."""

from PIL import Image

from app.services.analytics import site_reader
from app.services.content import deck_pictures as dp


def _site(candidates):
    return {"success": True, "url": "https://acme.example/", "image_candidates": candidates}


def _serve(monkeypatch, candidates, images):
    """`images` maps a fetched URL to (size, colour) or None for one that will not load."""
    fetched = []

    def load(url):
        fetched.append(url)
        spec = images.get(url)
        return Image.new("RGBA", spec[0], spec[1]) if spec else None

    monkeypatch.setattr(site_reader, "read_site", lambda url: _site(candidates))
    monkeypatch.setattr(site_reader, "load_image", load)
    return fetched


def test_one_picture_per_face_fetched_at_full_size_not_once_per_thumbnail(monkeypatch):
    candidates = [
        {"url": "https://acme.example/_next/image?url=%2Fteam%2Fana.webp%3Fv%3D4&w=64&q=75",
         "source": "page image", "alt": ""},
        {"url": "https://acme.example/_next/image?url=%2Fteam%2Fana.webp%3Fv%3D4&w=128&q=75",
         "source": "page image", "alt": ""},
        {"url": "https://acme.example/_next/image?url=%2Fteam%2Fsales-ben.webp&w=64&q=75",
         "source": "page image", "alt": ""},
    ]
    fetched = _serve(monkeypatch, candidates, {
        "https://acme.example/team/ana.webp?v=4": ((600, 600), "#aa0000"),
        "https://acme.example/team/sales-ben.webp": ((600, 600), "#00aa00"),
    })
    got = dp.site_pictures("acme.example")
    assert fetched == ["https://acme.example/team/ana.webp?v=4",
                       "https://acme.example/team/sales-ben.webp"]
    assert [(p.id, p.name, p.width) for p in got["pictures"]] == [("p1", "ana", 600),
                                                                 ("p2", "sales ben", 600)]
    assert got["pictures"][1].listing() == 'p2: "sales ben" (square, 600x600, page image)'


def test_a_picture_is_named_by_its_alt_text_then_its_file_and_a_banner_as_a_banner(monkeypatch):
    candidates = [
        {"url": "https://acme.example/og.png", "source": "og:image"},
        {"url": "https://acme.example/img/IMG_0042.jpg", "source": "page image",
         "alt": "The warehouse floor in Pune"},
        {"url": "https://acme.example/img/product-dashboard.png", "source": "page image", "alt": ""},
    ]
    _serve(monkeypatch, candidates, {c["url"]: ((1200, 630), "#333333") for c in candidates})
    names = [p.name for p in dp.site_pictures("https://acme.example")["pictures"]]
    assert names == ["the site's share banner", "The warehouse floor in Pune", "product dashboard"]


def test_the_mark_is_the_sites_own_and_a_clear_one_beats_a_bigger_boxed_one(monkeypatch):
    candidates = [
        {"url": "https://acme.example/apple-icon.png", "source": "site icon"},
        {"url": "https://acme.example/icon.png", "source": "site icon"},
        {"url": "https://acme.example/favicon.ico", "source": "site icon"},
        {"url": "https://acme.example/team/founder.jpg", "source": "page image", "alt": "Founder"},
    ]
    _serve(monkeypatch, candidates, {
        "https://acme.example/apple-icon.png": ((180, 180), (255, 255, 255, 255)),
        "https://acme.example/icon.png": ((96, 96), (0, 0, 0, 0)),
        "https://acme.example/favicon.ico": ((16, 16), (0, 0, 0, 0)),
        "https://acme.example/team/founder.jpg": ((800, 800), "#444444"),
    })
    got = dp.site_pictures("https://acme.example")
    assert (got["logo"].width, got["logo"].source) == (96, "site icon")
    # a page photo is never passed off as the mark, and the mark is never offered as a picture
    assert [p.name for p in got["pictures"]] == ["Founder"]


def test_icons_pixels_and_pictures_that_will_not_load_are_not_offered(monkeypatch):
    candidates = [
        {"url": "https://acme.example/pixel.gif", "source": "page image", "alt": ""},
        {"url": "https://acme.example/arrow.png", "source": "page image", "alt": ""},
        {"url": "https://acme.example/gone.jpg", "source": "page image", "alt": ""},
        {"url": "https://acme.example/office.jpg", "source": "page image", "alt": ""},
    ]
    _serve(monkeypatch, candidates, {
        "https://acme.example/pixel.gif": ((1, 1), "#ffffff"),
        "https://acme.example/arrow.png": ((48, 48), "#ffffff"),
        "https://acme.example/office.jpg": ((1600, 900), "#888888"),
    })
    got = dp.site_pictures("https://acme.example")
    assert [p.name for p in got["pictures"]] == ["office"] and got["logo"] is None


def test_a_site_that_cannot_be_read_is_a_deck_without_pictures_not_a_failed_deck(monkeypatch):
    empty = {"logo": None, "pictures": []}
    assert dp.site_pictures("") == empty
    monkeypatch.setattr(site_reader, "read_site", lambda url: {"success": False, "error": "404"})
    assert dp.site_pictures("https://acme.example") == empty

    def boom(url):
        raise RuntimeError("network down")

    monkeypatch.setattr(site_reader, "read_site", boom)
    assert dp.site_pictures("https://acme.example") == empty
