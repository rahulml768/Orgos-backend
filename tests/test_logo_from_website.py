"""The logo taken from a company's website: only a real logo, sized for the sidebar."""

import base64
import io

from PIL import Image

from app.services.company import logo_from_website as lw


def _img(size, color=(255, 255, 255, 255)):
    return Image.new("RGBA", size, color)


def _decode(data_url):
    return Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1])))


def test_a_light_logo_keeps_its_transparency_and_is_shrunk():
    img = Image.new("RGBA", (900, 300), (0, 0, 0, 0))
    img.paste((245, 158, 11, 255), (0, 0, 300, 300))
    out = lw.to_data_url(img)
    assert out.startswith("data:image/png;base64,") and len(out) <= lw._MAX_CHARS
    back = _decode(out)
    assert max(back.size) <= lw._MAX_SIDE
    assert back.getpixel((back.size[0] - 1, 0))[3] == 0          # still transparent where it was


def test_a_dark_logo_is_set_on_white_so_it_shows_on_the_dark_sidebar():
    img = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
    img.paste((10, 10, 40, 255), (20, 20, 180, 80))
    back = _decode(lw.to_data_url(img))
    assert back.getpixel((0, 0))[:3] == (255, 255, 255) and back.getpixel((0, 0))[3] == 255


def test_only_labelled_logos_and_site_icons_are_candidates(monkeypatch):
    sizes = {"https://x.com/hero.jpg": (1200, 600), "https://x.com/logo.png": (400, 120),
             "https://x.com/apple-touch-icon.png": (180, 180), "https://x.com/tiny.ico": (16, 16)}
    import app.services.analytics.site_reader as sr
    monkeypatch.setattr(sr, "load_image", lambda url: _img(sizes[url]))
    picked = lw._pick([
        {"url": "https://x.com/hero.jpg", "source": "page image", "alt": "our team"},       # a photo: never
        {"url": "https://x.com/tiny.ico", "source": "site icon"},                           # too small
        {"url": "https://x.com/apple-touch-icon.png", "source": "site icon"},
        {"url": "https://x.com/logo.png", "source": "page image", "alt": "Acme logo"},      # labelled wins
    ])
    assert picked.size == (400, 120)


def test_no_usable_logo_is_none_not_an_error(monkeypatch):
    monkeypatch.setattr(lw, "_read", lambda url: {"success": False})
    assert lw.find_logo("https://nope.example") is None
    assert lw.find_logo("") is None and lw.find_logo(None) is None


def test_an_uploaded_logo_is_never_replaced_without_asking(monkeypatch):
    import app.repositories.company_repository as cr

    class Repo:
        def get_by_id(self, _id): return {"logo_url": "data:image/png;base64,AAAA", "website": "https://x.com"}
        def update(self, *_a): raise AssertionError("must not write")

    monkeypatch.setattr(cr, "CompanyRepository", Repo)
    monkeypatch.setattr(lw, "find_logo", lambda w: (_ for _ in ()).throw(AssertionError("must not fetch")))
    out = lw.set_from_website("00000000-0000-0000-0000-000000000001")
    assert out["kept"] and out["logo_url"].endswith("AAAA")
