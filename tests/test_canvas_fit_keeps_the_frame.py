"""A designed canvas is brought to the platform's shape without cutting what is in it.

The brand's ground is a soft wash, not one flat colour. Read as "not flat", a live canvas was
centre-cropped to LinkedIn's shape and its top-right logo lost its top. What decides is
whether anything is drawn at the edge: a bare edge is carried outward, so the wash continues;
only content running into the edge is cropped.
"""
import random

from PIL import Image

import app.services.content.canvas_designer as cd

LINKEDIN = (2400, 1256)          # twice 1200x628, the size the canvas is rendered at


def _wash(w=1600, h=900):
    """A vertical cream-to-lavender wash with a slight left-to-right drift - as strong as the
    live one, which is more than the old one-colour test let through (a spread over 24)."""
    im = Image.new("RGB", (w, h))
    px = im.load()
    for y in range(h):
        for x in range(0, w):
            t, s = y / (h - 1), x / (w - 1)
            px[x, y] = (round(250 - 20 * t), round(245 - 30 * t + 4 * s), round(236 + 12 * t))
    return im


def test_a_wash_ground_is_widened_not_cropped_so_the_top_right_logo_keeps_its_top(tmp_path):
    im = _wash()
    im.paste(Image.new("RGB", (150, 26), (150, 95, 220)), (1400, 4))   # a logo hugging the top edge
    path = tmp_path / "c.png"
    im.save(path)
    cd._fit_canvas(str(path), "linkedin")
    out = Image.open(path).convert("RGB")
    assert out.size == LINKEDIN
    # Widened, not cropped: all 900 rows map onto the output, so a logo 4px from the edge is
    # still drawn - the centre crop took the top 31 rows and this logo with them.
    wide = round(900 * LINKEDIN[0] / LINKEDIN[1])
    x = round(((wide - 1600) // 2 + 1475) * LINKEDIN[0] / wide)
    seen = out.getpixel((x, round(16 * LINKEDIN[1] / 900)))
    assert sum(abs(a - b) for a, b in zip(seen, (150, 95, 220))) < 30, seen


def test_the_added_strip_continues_the_wash_down_its_height(tmp_path):
    im = _wash()
    path = tmp_path / "c.png"
    im.save(path)
    cd._fit_canvas(str(path), "linkedin")
    out = Image.open(path).convert("RGB")
    top, bottom = out.getpixel((2, 4)), out.getpixel((2, LINKEDIN[1] - 5))
    # The strip carries the edge's own gradient: cream at the top, lavender at the bottom -
    # not one median colour that would show as a band beside the picture.
    assert sum(abs(a - b) for a, b in zip(top, im.getpixel((0, 0)))) < 10
    assert sum(abs(a - b) for a, b in zip(bottom, im.getpixel((0, 899)))) < 10


def test_a_photograph_to_the_border_is_still_cropped(tmp_path):
    rnd = random.Random(7)
    im = Image.new("RGB", (1600, 900))
    px = im.load()
    for y in range(900):
        for x in (0, 1, 2, 1597, 1598, 1599):
            px[x, y] = (rnd.randrange(256), rnd.randrange(256), rnd.randrange(256))
    path = tmp_path / "c.png"
    im.save(path)
    cd._fit_canvas(str(path), "linkedin")
    out = Image.open(path).convert("RGB")
    assert out.size == LINKEDIN
    # Cropped, not widened: the noisy left edge is still the left edge.
    edge = [out.getpixel((0, y)) for y in range(0, LINKEDIN[1], 40)]
    assert max(max(c) - min(c) for c in zip(*edge)) > 60


def test_a_frame_already_in_shape_is_only_resized(tmp_path):
    im = _wash(1200, 628)
    path = tmp_path / "c.png"
    im.save(path)
    cd._fit_canvas(str(path), "linkedin")
    assert Image.open(path).size == LINKEDIN
