"""The founder's own logo - uploaded once, and still there after the next deploy.

The logo every image, canvas and deck composites is a FILE on the server's disk
(storage/assets/<company>/brand/logo.png), read off the company's site at signup. That was
fine for a logo nobody chose: a host that starts every deploy on a fresh disk loses it, and
`CreativeDesigner._brand_logo_path` simply reads the site again. It is not fine for one the
founder uploaded because the site's was wrong - the same re-read would quietly put the
wrong one back.

So an uploaded logo lives in two places. Supabase storage is the record and survives
deploys; the disk copy is what the renderers open, restored from storage when it has gone.
And it is marked in the brand identity (`founder_set` holds "logo"), which is what tells the
site capture to leave it alone.

A PNG, always. Every reader opens `logo.png` and composites it with an alpha channel, so
whatever arrives - JPEG, WebP - is converted once here rather than handled in four places.
"""
from __future__ import annotations

import io
from pathlib import Path

from app.core.logger import get_logger

log = get_logger(__name__)

#: Created by migrations/125_brand_assets_bucket.sql. Private: nothing outside the app
#: reads it, and the app reads it with the service key.
BUCKET = "brand-assets"
MAX_BYTES = 5 * 1024 * 1024
#: Big enough for a title slide, small enough to composite quickly.
MAX_SIDE = 1024
ACCEPTED_FORMATS = {"PNG", "JPEG", "WEBP", "GIF"}


def logo_path(company_id: str) -> Path:
    from app.services.content.asset_generation_service import _STORAGE_ROOT
    return _STORAGE_ROOT / company_id / "brand" / "logo.png"


def _storage_key(company_id: str) -> str:
    return f"{company_id}/logo.png"


def is_founder_logo(company_id: str) -> bool:
    """Did the founder upload the logo on file? Then nothing reads the site's over it."""
    try:
        from app.services.company.brand_review_service import load_identity
        return "logo" in (load_identity(company_id).get("founder_set") or [])
    except Exception as e:
        log.debug(f"founder logo check failed for {company_id}: {e}")
        return False


def to_png(data: bytes) -> bytes:
    """Validate an uploaded image and return it as an RGBA PNG. Raises ValueError with a
    sentence fit to show the founder."""
    if not data:
        raise ValueError("That file is empty.")
    if len(data) > MAX_BYTES:
        raise ValueError("That image is over 5 MB - export a smaller one and try again.")
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt = (im.format or "").upper()
            if fmt not in ACCEPTED_FORMATS:
                raise ValueError("Upload the logo as a PNG, JPG or WebP image.")
            im.load()
            rgba = im.convert("RGBA")
    except ValueError:
        raise
    except Exception:
        # SVG lands here too: Pillow cannot rasterise it, and saying so beats a blank mark.
        raise ValueError("That does not look like an image we can use - upload a PNG, JPG "
                         "or WebP (an SVG needs exporting to PNG first).")
    if max(rgba.size) > MAX_SIDE:
        rgba.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    rgba.save(out, format="PNG", optimize=True)
    return out.getvalue()


def save_founder_logo(company_id: str, data: bytes) -> dict:
    """Store an uploaded logo and mark it as the founder's. Returns {"persisted": bool}:
    False means it is on disk only, and will not survive a redeploy until the bucket
    exists."""
    png = to_png(data)

    path = logo_path(company_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)

    persisted = False
    try:
        from app.db.client import supabase
        supabase.storage.from_(BUCKET).upload(
            _storage_key(company_id), png, {"content-type": "image/png", "upsert": "true"})
        persisted = True
    except Exception as e:
        log.warning(f"founder logo for {company_id[:8]} not stored in '{BUCKET}' - it will "
                    f"not survive a redeploy (run migrations/125_brand_assets_bucket.sql): {e}")

    _mark_founder_logo(company_id)
    log.info(f"founder logo saved for {company_id[:8]} ({len(png)} bytes, "
             f"{'persisted' if persisted else 'disk only'})")
    return {"persisted": persisted}


def _mark_founder_logo(company_id: str) -> None:
    from app.services.company import brand_review_service as brand

    ident = brand.load_identity(company_id)
    ident["founder_set"] = sorted(set(ident.get("founder_set") or []) | {"logo"})
    ident["logo_rules"] = ("Real logo on file, uploaded by the founder. Composite the file - "
                           "never let a model draw it.")
    if not brand._save_identity(company_id, ident):
        raise ValueError("The logo was saved but could not be recorded - try again.")


def restore_founder_logo(company_id: str) -> Path | None:
    """The disk copy of the founder's logo, fetched back from storage if a deploy took it.
    None when the founder never uploaded one, or it cannot be fetched."""
    path = logo_path(company_id)
    if not is_founder_logo(company_id):
        return None
    if path.exists():
        return path
    try:
        from app.db.client import supabase
        data = supabase.storage.from_(BUCKET).download(_storage_key(company_id))
    except Exception as e:
        log.warning(f"founder logo for {company_id[:8]} could not be restored: {e}")
        return None
    if not data:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    log.info(f"founder logo restored from storage for {company_id[:8]}")
    return path


def founder_logo_image(company_id: str):
    """The founder's logo as an RGBA PIL image, for renderers that take one. None if unset."""
    path = restore_founder_logo(company_id)
    if not path:
        return None
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.convert("RGBA")
    except Exception as e:
        log.warning(f"founder logo unreadable for {company_id[:8]}: {e}")
        return None
