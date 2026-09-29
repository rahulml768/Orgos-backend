"""One Chromium at a time, always closed: the backend was being killed for memory.

Measured on this code with a real headless shell: three creatives requested at once peaked
at 901 MB when each launched its own browser, and 493 MB through the shared slot - against
a 512 MB instance. These tests hold the behaviour without needing a browser installed.
"""
import threading
import time
import types

import pytest

from app.core import page_render as pr


class FakeBrowser:
    def __init__(self, log):
        self.log, self.closed = log, False

    def close(self):
        self.closed = True
        self.log.append("close")


@pytest.fixture
def fake_playwright(monkeypatch):
    state = {"live": 0, "max_live": 0, "launched": [], "log": []}

    class Chromium:
        def launch(self, args):
            state["live"] += 1
            state["max_live"] = max(state["max_live"], state["live"])
            b = FakeBrowser(state["log"])
            b.args = args
            state["launched"].append(b)
            return b

    class Manager:
        def __enter__(self):
            return types.SimpleNamespace(chromium=Chromium())

        def __exit__(self, *exc):
            state["live"] -= 1
            return False

    import playwright.sync_api
    monkeypatch.setattr(playwright.sync_api, "sync_playwright", lambda: Manager())
    monkeypatch.setattr(pr, "_BROWSER_SLOT", threading.BoundedSemaphore(1))
    return state


def test_callers_take_turns_instead_of_launching_together(fake_playwright):
    def render():
        with pr.browser():
            time.sleep(0.05)

    threads = [threading.Thread(target=render) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(fake_playwright["launched"]) == 4
    assert fake_playwright["max_live"] == 1


def test_the_browser_is_closed_even_when_the_render_fails(fake_playwright):
    with pytest.raises(ValueError):
        with pr.browser():
            raise ValueError("page crashed")
    assert fake_playwright["launched"][0].closed
    with pr.browser():                                  # and the slot was given back
        pass
    assert len(fake_playwright["launched"]) == 2


def test_a_caller_that_waits_too_long_gives_up(fake_playwright, monkeypatch):
    monkeypatch.setattr(pr, "BROWSER_WAIT_SECONDS", 0.05)
    held = threading.Event()
    release = threading.Event()

    def hold():
        with pr.browser():
            held.set()
            release.wait(2)

    t = threading.Thread(target=hold)
    t.start()
    held.wait(2)
    with pytest.raises(pr.BrowserBusy):
        with pr.browser():
            pass
    release.set()
    t.join()


def test_every_launch_uses_the_memory_flags(fake_playwright):
    with pr.browser(extra_args=("--font-render-hinting=none",)):
        pass
    args = fake_playwright["launched"][0].args
    assert "--renderer-process-limit=1" in args and "--disable-dev-shm-usage" in args
    assert args[-1] == "--font-render-hinting=none"


def test_text_reads_skip_images_media_and_fonts():
    handled = {}

    class Page:
        def route(self, pattern, handler):
            self.handler = handler

    class Route:
        def __init__(self, kind):
            self.request = types.SimpleNamespace(resource_type=kind)

        def abort(self):
            handled[self.request.resource_type] = "aborted"

        def continue_(self):
            handled[self.request.resource_type] = "loaded"

    page = Page()
    pr.skip_heavy_resources(page)
    for kind in ("image", "media", "font", "document", "script", "stylesheet", "xhr"):
        page.handler(Route(kind))
    assert handled == {"image": "aborted", "media": "aborted", "font": "aborted",
                       "document": "loaded", "script": "loaded", "stylesheet": "loaded",
                       "xhr": "loaded"}


def test_nothing_else_launches_a_browser_directly():
    import pathlib
    root = pathlib.Path(pr.__file__).resolve().parents[1]
    offenders = [str(p.relative_to(root)) for p in root.rglob("*.py")
                 if p.name != "page_render.py" and "chromium.launch(" in p.read_text("utf-8")]
    assert offenders == []


def test_the_video_poster_is_found_holding_one_frame_at_a_time(monkeypatch):
    """Collecting 200 decoded frames to index one was ~430 MB for a 150-frame 720p clip."""
    from app.services.content.asset_generation_service import AssetGenerationService
    import imageio.v3 as iio
    handed = []

    def imiter(_path):
        for i in range(90):
            frame = f"frame-{i}"
            handed.append(frame)
            yield frame

    monkeypatch.setattr(iio, "imiter", imiter)
    assert AssetGenerationService._poster_frame("clip.mp4") == "frame-30"   # a third in
    monkeypatch.setattr(iio, "imiter", lambda _p: iter(()))
    assert AssetGenerationService._poster_frame("empty.mp4") is None
