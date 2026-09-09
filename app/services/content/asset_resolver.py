"""Resolve the Director's asset_need against real sources, in code, in this order.

The Director says WHAT the frame needs. This module says WHERE it comes from.
That order is not a prompt and not a preference: it is the tuple below, and the
resolver walks it. A model that 'decides' to generate an image while a screenshot
already sits in the library is the bug this exists to make impossible.

Stock photos are not in the list. Last or never, and here it is never.
"""
from __future__ import annotations

from typing import Callable

from app.core.logger import get_logger

log = get_logger(__name__)

#: The order, in one place. Tests assert this tuple. Nothing downstream may
#: reorder it, and nothing may insert stock in front of any of these.
RESOLVE_ORDER = ("existing_assets", "capture_site", "css_visual", "ai")


def match_section(hint: str, sections: list[dict] | None) -> str | None:
    """Pick a capture_site selector whose label matches the Director's hint."""
    needle = (hint or "").strip().lower()
    if not needle:
        return None
    for row in sections or []:
        label = str(row.get("label") or "").lower()
        sel = str(row.get("selector") or "").strip()
        if sel and (needle in label or label in needle):
            return sel
    return None


def _hit(path: str | None = None, asset_id: str | None = None, **extra) -> dict | None:
    path = (path or extra.get("file_path") or "").strip() or None
    asset_id = (asset_id or extra.get("id") or "").strip() or None
    if not path and not asset_id:
        return None
    out = {"path": path, "asset_id": asset_id, "file_path": path}
    out.update(extra)
    return out


def resolve_asset(
    need: dict | None,
    *,
    find_existing: Callable[..., list] | None = None,
    capture_site: Callable[..., dict | None] | None = None,
    make_css: Callable[..., dict | None] | None = None,
    generate_ai: Callable[..., dict | None] | None = None,
    site_url: str = "",
    width: int = 1200,
    height: int = 628,
    palette: list[str] | None = None,
    only: str = "",
) -> dict:
    """Walk RESOLVE_ORDER. Stop at the first source that actually produces a file.

    `need.kind == "none"` means the direction is the visual (spotlight, editorial) and
    no picture should be fetched. Every other kind is a hint, not a skip-list: existing
    assets are still tried first even when the Director said `ai`.
    """
    need = need if isinstance(need, dict) else {}
    kind = str(need.get("kind") or "").strip().lower()
    tried: list[str] = []
    empty = {
        "source": "none",
        "path": None,
        "asset_id": None,
        "tried": tried,
        "sections": [],
        "query": str(need.get("query") or ""),
    }
    if kind == "none":
        return empty

    query = str(need.get("query") or "").strip()
    url = str(need.get("url") or site_url or "").strip()
    hint = str(need.get("section_hint") or "").strip()
    css_style = str(need.get("css_style") or "gradient").strip() or "gradient"
    ai_prompt = str(need.get("ai_prompt") or query or "").strip()

    sources = {
        "existing_assets": lambda: _from_existing(find_existing, query),
        "capture_site": lambda: _from_capture(capture_site, url, hint),
        "css_visual": lambda: _from_css(make_css, css_style, width, height, palette),
        "ai": lambda: _from_ai(generate_ai, ai_prompt, width, height),
    }

    # RESOLVE_ORDER exists to stop a MODEL from generating while a screenshot sits in
    # the library. It was never meant to overrule the founder: told in plain words to
    # make the picture, walking to a site capture first is disobedience, not thrift.
    # `only` is that instruction and nothing else - the order is untouched without it.
    walk = (only,) if only in RESOLVE_ORDER else RESOLVE_ORDER
    # `only="ai"` still needs a card if the generator returns nothing. The comment
    # below already said css is that fallback; the walk was just `("ai",)`, so a
    # refused 0G backdrop left the founder with no image and a timed-out chat.
    if only == "ai":
        walk = ("ai", "css_visual")

    # A SCREENSHOT IS NOT SOMETHING YOU ARRIVE AT BY ACCIDENT. Every other source here
    # produces decoration - a texture, a gradient, a made picture - and landing on the
    # wrong one costs a duller frame. A capture is a claim: this is our product, here it
    # is, go and look. Reached as a fallback because the library happened to be empty, it
    # put the same homepage behind three different posts, and behind announcements that
    # were not about the product at all. So it runs when it was asked for - the Director
    # said `site_section`, or the caller named it - and not because nothing else answered.
    if kind != "site_section" and only != "capture_site":
        walk = tuple(n for n in walk if n != "capture_site")

    # AND `ai` MEANS A MADE PICTURE, not a gradient that got there first. css_visual sits
    # ahead of ai in the default order because it is free and usually enough - but when
    # the Director has asked for a picture and written the prompt for it, arriving at a
    # CSS wash instead answers a different question. css stays behind it as the fallback
    # for when generation fails.
    if kind == "ai" and not only:
        walk = tuple(n for n in ("existing_assets", "ai", "css_visual") if n in walk)
    for name in walk:
        fn = sources.get(name)
        if fn is None:
            continue
        tried.append(name)
        try:
            got = fn()
        except Exception as e:
            log.warning(f"asset resolver {name} failed: {e}")
            got = None
        if not got:
            continue
        path = got.get("path") or got.get("file_path")
        return {
            "source": name,
            "path": path,
            "asset_id": got.get("asset_id") or got.get("id"),
            "tried": list(tried),
            "sections": got.get("sections") or [],
            "query": query,
            "selector": got.get("selector"),
        }
    return empty


def _from_existing(find_existing, query: str) -> dict | None:
    if find_existing is None:
        return None
    # A BLANK QUERY IS NOT A MATCH FOR EVERYTHING. Asked for `existing` with nothing to
    # look for, the search dropped its filter and handed back the company's newest asset
    # of any kind - whatever happened to be rendered last became the next post's
    # background. With nothing to search on there is nothing to reuse: fall through.
    if not (query or "").strip():
        return None
    rows = find_existing(query) or []
    if not rows:
        return None
    row = rows[0] if isinstance(rows, list) else rows
    if not isinstance(row, dict):
        return None
    return _hit(
        path=row.get("file_path") or row.get("path"),
        asset_id=row.get("id") or row.get("asset_id"),
        **{k: row[k] for k in ("prompt", "platform", "style") if k in row},
    )


def _from_capture(capture_site, url: str, hint: str) -> dict | None:
    if capture_site is None or not url:
        return None
    first = capture_site(url=url, selector=None) or None
    if not first or not (first.get("path") or first.get("file_path") or first.get("success")):
        return None
    sections = first.get("sections") or []
    sel = match_section(hint, sections)
    if sel:
        second = capture_site(url=url, selector=sel) or None
        if second and (second.get("path") or second.get("file_path")):
            second = dict(second)
            second["sections"] = sections
            second["selector"] = sel
            return _hit(
                path=second.get("file_path") or second.get("path"),
                asset_id=second.get("asset_id") or second.get("id"),
                sections=sections, selector=sel,
            )
    return _hit(
        path=first.get("file_path") or first.get("path"),
        asset_id=first.get("asset_id") or first.get("id"),
        sections=sections, selector=first.get("selector"),
    )


def _from_css(make_css, style: str, width: int, height: int, palette) -> dict | None:
    if make_css is None:
        return None
    got = make_css(style=style, width=width, height=height, palette=palette)
    if not got:
        return None
    return _hit(
        path=got.get("file_path") or got.get("path"),
        asset_id=got.get("asset_id") or got.get("id"),
        style=style,
    )


def _from_ai(generate_ai, prompt: str, width: int, height: int) -> dict | None:
    if generate_ai is None or not prompt:
        return None
    got = generate_ai(prompt=prompt, width=width, height=height)
    if not got:
        return None
    return _hit(
        path=got.get("file_path") or got.get("path"),
        asset_id=got.get("asset_id") or got.get("id"),
    )
